import re
import unicodedata

from ..contracts import Rejected, words
from .contracts import Token

_WORD = re.compile(r"[^\W_]+(?:[\u0300-\u036f]+|[-’'./][^\W_]+)*", re.UNICODE)


def fold(value):
    return unicodedata.normalize('NFKC', value).casefold()


def lex(text):
    return tuple(Token(fold(match.group()), match.start(), match.end())
                 for match in _WORD.finditer(text))


def entry_tokens(text):
    return tuple(entry_token.text for entry_token in lex(text))


def entry_span(tokens, original, selected, replacement):
    left, right = tokens[0].start, tokens[-1].end
    return {'span': [left, right], 'before': original[left:right],
            'after': ' '.join(replacement), 'rule': selected}


def dictionary(entry_rules):
    entries = entry_rules.get('invoice_client_need_aliases', {})
    if not isinstance(entries, dict) or len(entries) > 1000:
        raise Rejected('invalid-dictionary', 'aliases must be a bounded map')
    entry_cleaned_aliases = {}
    for source, entry_target in entries.items():
        if not isinstance(entry_target, str) or len(source) > 120 or len(entry_target) > 120:
            raise Rejected('invalid-dictionary', 'each alias and expansion must be short text')
        original, replacement = entry_tokens(source), entry_tokens(entry_target)
        if not original or not replacement or (original in entry_cleaned_aliases and entry_cleaned_aliases[original] != replacement):
            raise Rejected('invalid-dictionary', 'normalized alias keys must be nonempty and unambiguous')
        if any(any(ch.isdigit() for ch in word) for word in original) and not set(original) <= set(replacement):
            raise Rejected('protected-model-code', 'numeric identifiers must be preserved by alias expansion')
        entry_cleaned_aliases[original] = replacement
    return entry_cleaned_aliases


def expand(text, entry_dictionary):
    tokens = lex(text)
    entry_terms = tuple(entry_token.text for entry_token in tokens)
    entry_maximum_terms = max(map(len, entry_dictionary), default=0)
    entry_result, entry_changes = [], []
    offset = 0
    while offset < len(tokens):
        for entry_width in range(min(entry_maximum_terms, len(tokens) - offset), 0, -1):
            phrase = entry_terms[offset:offset + entry_width]
            if phrase in entry_dictionary:
                expansion = entry_dictionary[phrase]
                entry_result.extend(expansion)
                entry_changes.append(entry_span(tokens[offset:offset + entry_width], text, 'published-alias', expansion))
                offset += entry_width
                break
        else:
            entry_result.append(entry_terms[offset])
            offset += 1
    return tuple(entry_result), entry_changes


def exact_limits(text, entry_terms, markers):
    tokens = lex(text)
    query_model = {entry_token.text for entry_token in tokens if any(char.isdigit() for char in entry_token.text)}
    if not query_model <= set(entry_terms):
        raise Rejected('model-not-preserved', 'query rewriting lost a model identifier')
    groups = {fold(value) for value in markers}
    if groups and len(query_model & groups) > 1:
        raise Rejected('ambiguous-model', 'choose a single requested model')
    return query_model


from .contracts import AREA


def apply(entry_draft, invoice_client_need, entry_rules):
    marker = re.compile(r'(?<!\S)' + re.escape(AREA) + r':(?:"([^"]+)"|([^\s"]+))', re.I)
    entry_matches_in_scope = list(marker.finditer(entry_draft.text))
    areas = {fold(match[1] or match[2]).strip() for match in entry_matches_in_scope}
    if len(areas) > 1 or (AREA in invoice_client_need.options and areas - {entry_draft.entry_area}):
        raise Rejected('conflicting-area', f'{AREA} values disagree')
    blanked = list(entry_draft.text)
    for match in entry_matches_in_scope:
        blanked[match.start():match.end()] = ' ' * len(match.group())
    if areas:
        entry_draft.entry_area = areas.pop()
    entry_draft.entry_terms, entry_draft.entry_changes = expand(''.join(blanked), dictionary(entry_rules))
    leftovers = AREA + ':'
    if re.search(r'(?<!\S)' + re.escape(leftovers), ''.join(blanked), re.I):
        raise Rejected('invalid-facet', f'{AREA} requires a value')
    predicates = invoice_client_need.options.get('invoice_client_need_additional_terms', [])
    for word in words(predicates, 'invoice_client_need_additional_terms'):
        added = entry_tokens(word)
        if len(added) != 1:
            raise Rejected('compound-include-term', 'each include_terms item must name one term')
        entry_draft.entry_terms += added

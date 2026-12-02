
from ..contracts import InvoiceEntrypointMatch, Rejected, finite, words
from .contracts import entry_terms


def cap(rules):
    value = rules.get('recall_limit', 100)
    if type(value) is not int or not 1 <= value <= 300:
        raise Rejected('invalid-recall-limit', 'recall_limit must be between 1 and 300')
    return value


def ordered(values):
    return sorted(values, key=lambda entry_option: (-entry_option.entry_score, entry_option.key))


def minimum_coverage(size, rules):
    ratio = finite(rules.get('minimum_coverage', 0.45), 'minimum_coverage', 0.01, 1.0)
    return max(1, int(size * ratio + 0.99999999))


def entry_phrase_exclusions(entry_query, candidate_words):
    raw = entry_query.invoice_client_need.options.get('exclude_terms', [])
    entry_blocked = {word for phrase in words(raw, 'exclude_terms') for word in entry_terms(phrase)}
    return bool(entry_blocked & set(candidate_words))


def find_invoice_entrypoints(entry_query, entry_index, entry_rules):
    entry_query_value = set(entry_query.entry_terms)
    entry_floor = minimum_coverage(len(entry_query_value), entry_rules)
    entry_matches_in_scope = []
    for key, entry_record in entry_index.invoice_entrypoint_records.items():
        if entry_phrase_exclusions(entry_query, entry_terms(entry_record['receipt_caption'])):
            continue
        title = entry_terms(entry_record['receipt_caption'])
        fields = entry_record.get('invoice_entrypoint_terms', [])
        descriptors = (entry_terms(' '.join(value for value in fields if isinstance(value, str)))
                       if isinstance(fields, list) else ())
        exact = set(title) & entry_query_value
        supplementary = set(descriptors) & entry_query_value
        if len(exact | supplementary) < entry_floor:
            continue
        codes = [word for word in entry_query_value if any(character.isdigit() for character in word)]
        if codes and not set(codes) <= exact | supplementary:
            continue
        if entry_query.invoice_client_need.options.get('exact_phrase') is True and not any(
            title[i:i + len(entry_query.entry_terms)] == entry_query.entry_terms for i in range(len(title))
        ):
            continue
        route = entry_record.get('channel', '')
        if isinstance(route, str) and route.casefold() in entry_query_value:
            sources = ('structured', 'channel')
        else:
            sources = ('structured',)
        phrase = any(title[start:start + len(entry_query.entry_terms)] == entry_query.entry_terms for start in range(len(title)))
        entry_score = (3 * len(exact) + len(supplementary - exact) + 2 * phrase) / (1 + len(title) ** 0.5)
        entry_matches_in_scope.append(InvoiceEntrypointMatch(entry_record, entry_score, sources))
    return ordered(entry_matches_in_scope)


def invoice_entrypoint_sources(invoice_entrypoint_records, request, rules):
    choices = request.options.get('client_family_filter', [])
    if not isinstance(choices, list) or any(not isinstance(value, str) for value in choices):
        raise Rejected('invalid-entry-origin', 'origin selection must be a list of codes')
    stations = rules.get('plan_checkout_stations', [])
    permitted = rules.get('plan_checkout_sources', [])
    if not isinstance(stations, list) or not isinstance(permitted, list):
        raise Rejected('invalid-entry-provenance', 'publication must register its sources')
    if choices and not set(choices) <= set(stations):
        raise Rejected('unregistered-entry-origin', 'the selected origin is outside current coverage')
    if not choices and not permitted:
        return invoice_entrypoint_records
    return tuple(item for item in invoice_entrypoint_records
                 if (not choices or item.get('client_family') in choices)
                 and (not permitted or item.get('invoice_class') in permitted))



def entry_field_presence(records, input):
    entry_requested = input.options.get('entry_required_fields', [])
    if not isinstance(entry_requested, list) or len(entry_requested) > 8 or any(not isinstance(key, str) for key in entry_requested):
        raise Rejected('invalid-required-fields', 'required_fields needs up to eight names')
    required = frozenset(entry_requested)
    if not required:
        return records
    supported = frozenset(('receipt_success_pct', 'latency_budget_ms', 'minimum_app_build', 'support_wait_sec'))
    if not required <= supported:
        raise Rejected('invalid-required-fields', 'only known operational fields can be required')
    return tuple(invoice_entrypoint for invoice_entrypoint in records if all(invoice_entrypoint.get(key) is not None for key in required))

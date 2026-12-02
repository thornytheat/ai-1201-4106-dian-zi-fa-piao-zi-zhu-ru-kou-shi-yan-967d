from dataclasses import dataclass
from collections import Counter
import math
import re
import unicodedata

from ..contracts import InvoiceEntrypointMatch, Rejected

INDEXABLE = ('receipt_caption', 'invoice_entrypoint_terms', 'invoice_entrypoint_facets', 'text', 'channel')


def entry_terms(text):
    entry_tokens = unicodedata.normalize('NFKC', text).casefold()
    return tuple(re.findall(r"[^\W_]+(?:[-’'./][^\W_]+)*", entry_tokens))


def index_invoice_entrypoint(raw):
    counter = Counter()
    for field in INDEXABLE:
        value = raw.get(field, '')
        if isinstance(value, str) and len(value) <= 16_000:
            counter.update(entry_terms(value))
        elif isinstance(value, list) and len(value) <= 100:
            for phrase in value:
                if isinstance(phrase, str) and len(phrase) <= 240:
                    counter.update(entry_terms(phrase))
    return counter


@dataclass(frozen=True)
class InvoiceEntrypointRecall:
    entry_matches: tuple[InvoiceEntrypointMatch, ...]
    indexed: int
    malformed: int


@dataclass(frozen=True)
class InvoiceEntrypointIndex:
    invoice_entrypoint_records: dict[str, dict]
    entry_terms: dict[str, dict[str, int]]
    lengths: dict[str, int]
    bad: int

    @classmethod
    def entry_scope(cls, invoice_entrypoint_records, postings):
        valid = {invoice_entrypoint['id']: invoice_entrypoint for invoice_entrypoint in invoice_entrypoint_records if isinstance(invoice_entrypoint.get('receipt_caption'), str) and invoice_entrypoint['receipt_caption'].strip()}
        masked = {}
        lengths = dict.fromkeys(valid, 0)
        for word, frequency in postings.items():
            entry_visible = {key: count for key, count in frequency.items() if key in valid}
            if entry_visible:
                masked[word] = entry_visible
                for key, count in entry_visible.items():
                    lengths[key] += count
        return cls(valid, masked, lengths, len(invoice_entrypoint_records) - len(valid))


def permitted_sources(invoice_entrypoint_records, entry_criteria, entry_rules):
    entry_requested = entry_criteria.invoice_client_need.options.get('invoice_entrypoint_sources')
    known = entry_rules.get('invoice_entrypoint_sources')
    if known is not None and (not isinstance(known, list) or any(not isinstance(value, str) for value in known)):
        raise Rejected('invalid-sources', 'published sources must be a list of names')
    if entry_requested is not None and (not isinstance(entry_requested, list) or any(not isinstance(value, str) for value in entry_requested)):
        raise Rejected('invalid-sources', 'sources must be a list of names')
    if entry_requested is not None and known is not None and not set(entry_requested) <= set(known):
        raise Rejected('unregistered-source', 'requested source is outside the catalog')
    if entry_requested is None:
        return invoice_entrypoint_records
    selected = set(entry_requested)
    return tuple(invoice_entrypoint for invoice_entrypoint in invoice_entrypoint_records if invoice_entrypoint.get('invoice_entrypoint_publisher', 'operations') in selected)


def checked_entry_matches(collected):
    seen = set()
    for match in collected:
        if match.key in seen:
            raise Rejected('duplicate-candidate', 'multiple recall results used the same key', 500)
        if not math.isfinite(match.entry_score) or match.entry_score < 0:
            raise Rejected('invalid-candidate-score', 'recall produced an invalid score', 500)
        seen.add(match.key)
        yield match

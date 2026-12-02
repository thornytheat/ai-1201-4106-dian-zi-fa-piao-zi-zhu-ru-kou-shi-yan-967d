from ..contracts import Rejected
from .contracts import InvoiceClientNeedQuery, allow_required_terms, read_invoice_client_need, review_areas, start
from .formulation import apply, dictionary


def review_route_dictionary(entry_rules):
    dictionary(entry_rules)
    review_areas(entry_rules)
    allow_required_terms(frozenset(), entry_rules)


def parse_entry_query(invoice_client_need, entry_rules):
    entry_draft, required = start(invoice_client_need, entry_rules)
    apply(entry_draft, invoice_client_need, entry_rules)
    allowed = review_areas(entry_rules)
    allow_required_terms(required, entry_rules)
    if entry_draft.entry_area and allowed and entry_draft.entry_area not in allowed:
        raise Rejected('unknown-area', f'{entry_draft.entry_area} is outside published coverage')
    if not entry_draft.entry_terms and not entry_draft.write_invoice_assignment:
        raise Rejected('empty-terms', 'query contains no searchable terms')
    unique_terms = tuple(dict.fromkeys(entry_draft.entry_terms))
    if len(unique_terms) > 48:
        raise Rejected('too-many-terms', 'at most 48 distinct search terms are allowed')
    return InvoiceClientNeedQuery(invoice_client_need, unique_terms, entry_draft.entry_area, entry_draft.entry_minimum, required,
                       tuple(entry_draft.entry_changes), entry_draft.endpoints, entry_draft.followup, entry_draft.write_invoice_assignment, read_invoice_client_need(invoice_client_need.options))

from .contracts import InvoiceEntrypointRecall, InvoiceEntrypointIndex, checked_entry_matches, index_invoice_entrypoint as index_invoice_entrypoint, permitted_sources
from .matching import entry_field_presence, cap, find_invoice_entrypoints, invoice_entrypoint_sources


def retrieve_invoice_entrypoints(entry_criteria, entry_edition, visible_invoice_entrypoints):
    entry_scope = permitted_sources(visible_invoice_entrypoints, entry_criteria, entry_edition.entry_rules)
    entry_options = invoice_entrypoint_sources(entry_scope, entry_criteria.invoice_client_need, entry_edition.entry_rules)
    entry_index = InvoiceEntrypointIndex.entry_scope(entry_field_presence(entry_options, entry_criteria.invoice_client_need), entry_edition.postings)
    if entry_criteria.write_invoice_assignment:
        return InvoiceEntrypointRecall((), len(entry_index.invoice_entrypoint_records), entry_index.bad)
    entry_options = find_invoice_entrypoints(entry_criteria, entry_index, entry_edition.entry_rules)
    entry_verified = tuple(checked_entry_matches(entry_options))
    return InvoiceEntrypointRecall(entry_verified[:cap(entry_edition.entry_rules)], len(entry_index.invoice_entrypoint_records), entry_index.bad)

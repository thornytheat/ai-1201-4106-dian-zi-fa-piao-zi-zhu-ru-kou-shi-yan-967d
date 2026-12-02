from hashlib import sha256

from ..contracts import encode
from .contracts import InvoiceAssignmentCounts, FALLBACK, READY, SUBJECT_FIELD, verify_entry_items
from .receipt import entry_release_consistency, format_invoice_assignment, plan_checkout_report, document_entry_evidence, handoff_note, reconcile_reasons


def write_invoice_assignment(entry_edition, entry_query, entry_options, screened, entry_context, entry_selection):
    entry_docket = format_invoice_assignment(entry_selection, entry_query, entry_edition)
    verify_entry_items(entry_docket.items, SUBJECT_FIELD)
    document_entry_evidence(entry_docket.items, entry_selection.found)
    entry_counts = InvoiceAssignmentCounts(entry_options.indexed, len(entry_options.entry_matches), len(screened.entry_eligible),
                      len(entry_context.entry_matches), len(entry_docket.items))
    entry_response = {'state': READY if entry_docket.items else FALLBACK, 'items': entry_docket.items,
                'release': entry_edition.entry_edition_id, 'live_release': entry_edition.entry_head_version, 'at': entry_query.invoice_client_need.entry_as_of,
                'request_id': entry_query.invoice_client_need.entry_token, 'matched_terms': list(entry_query.entry_terms), 'rewrites': list(entry_query.entry_changes),
                'entry_processing_counts': entry_counts.as_dict(), 'reasons': reconcile_reasons(entry_options, screened, entry_context, entry_selection),
                'notes': list(entry_selection.notes)} | entry_docket.extra | plan_checkout_report(entry_docket, entry_selection, entry_query, entry_edition)
    if entry_query.write_invoice_assignment:
        entry_response['notes'].append(entry_query.write_invoice_assignment)
    if not entry_docket.items and not entry_response['reasons'] and not entry_query.write_invoice_assignment:
        entry_response['reasons']['no-match'] = 1
    action = handoff_note(entry_edition, entry_query, entry_docket.items, entry_response['reasons'])
    if action:
        entry_response['handoff'] = action
    entry_response.update(entry_release_consistency(entry_docket.items, entry_edition.entry_edition_id))
    entry_receipt_body = {field: value for field, value in entry_response.items() if field != 'request_id'}
    entry_response['receipt'] = sha256(encode(entry_receipt_body).encode()).hexdigest()[:24]
    return entry_response

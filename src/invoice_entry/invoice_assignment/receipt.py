from collections import Counter
from decimal import Decimal, ROUND_HALF_UP

from ..contracts import Rejected
from .contracts import InvoiceAssignment, SUBJECT_FIELD


def title_row(item):
    return {SUBJECT_FIELD: item.key, 'receipt_caption': item.invoice_entrypoint['receipt_caption'], 'row_version': item.invoice_entrypoint['_revision'],
            'recall_channels': list(item.entry_channels), 'order_score': item.entry_signals['route_priority_score']}


def cash(value):
    return str(Decimal(str(value)).quantize(Decimal('0.01'), rounding=ROUND_HALF_UP))


def reconcile_reasons(entry_options, screened, entry_context, entry_selection):
    entry_rejections = Counter(screened.entry_rejections)
    entry_rejections.update(entry_context.held)
    entry_rejections.update(entry_selection.holds)
    if entry_options.malformed:
        entry_rejections['unindexable-label'] += entry_options.malformed
    return dict(sorted(entry_rejections.items()))


def entry_proof_marker(entry_match):
    return { 'context': entry_match.entry_signals['route_observation_mode'], 'checks': list(entry_match.entry_signals.get('checks', ())) }


def handoff_note(entry_edition, entry_query, items, entry_rejections):
    messages = entry_edition.entry_rules.get('route_handoff_directory', {})
    if not isinstance(messages, dict):
        raise Rejected('invalid-handoff-rules', 'handoff_messages must be an object')
    if items:
        return None
    action = None
    if entry_query.write_invoice_assignment in messages:
        action = messages[entry_query.write_invoice_assignment]
    else:
        for code, _ in Counter(entry_rejections).most_common():
            if code in messages:
                action = messages[code]
                break
    if action is None:
        action = messages.get('default')
    if action is None:
        return None
    if not isinstance(action, dict) or set(action) != {'team', 'action'} or any(
        not isinstance(value, str) or not 0 < len(value) < 200 for value in action.values()
    ):
        raise Rejected('invalid-handoff-rules', 'a handoff requires a team and action')
    return action


def format_invoice_assignment(entry_selection, entry_query, entry_edition):
    if len(entry_selection.found) > 1:
        raise Rejected('duplicate-entry', 'route admitted multiple channels', 500)
    entry_routing = dict(entry_selection.route)
    output = []
    for entry_match in entry_selection.found:
        if entry_routing['variant'] != entry_match.invoice_entrypoint.get('variant'):
            raise Rejected('variant-mismatch', 'assignment and selected channel disagree', 500)
        reference = entry_match.invoice_entrypoint.get('target')
        if not isinstance(reference, str) or not reference.startswith('/') or reference.startswith('//'):
            raise Rejected('invalid-entry-target', 'the configured entry must be a local path')
        output.append(title_row(entry_match) | {'variant': entry_routing['variant'], 'target': reference,
                                        'entry_channel': entry_match.invoice_entrypoint['channel']})
    if not output:
        entry_routing['recordable'] = False
    return InvoiceAssignment(output, {'experiment': entry_routing})


def document_entry_evidence(records, selected):
    decisions = {entry_match.key: entry_match for entry_match in selected}
    for item in records:
        handle = item[SUBJECT_FIELD]
        entry_verified = decisions.get(handle)
        if entry_verified is None:
            raise Rejected('unknown-entry-decision', 'a receipt refers to a record outside the selected set', 500)
        lineage = entry_verified.entry_signals.get('invoice_entrypoint_evidence', [])
        value = entry_verified.entry_signals.get('estimated_latency_ms')
        if value is None:
            continue
        entry_version = entry_verified.entry_signals['route_rules_release']
        item['entry_context'] = {
            'estimated_latency_ms': value, 'unit': entry_verified.entry_signals['route_measure_unit'],
            'rules_revision': entry_version, 'source_observations': lineage,
        }


def plan_checkout_report(entry_docket, entry_selection, entry_query, entry_edition):
    selected = {entry_match.key: entry_match for entry_match in entry_selection.found}
    assignment = entry_docket.extra['experiment']
    if not entry_docket.items:
        return {'entry_available': False, 'can_log_exposure': False}
    entry_entry = selected[entry_docket.items[0][SUBJECT_FIELD]]
    latency = entry_entry.entry_signals.get('estimated_latency_ms')
    return {'entry_available': True, 'app_build_introduced': entry_entry.invoice_entrypoint['minimum_app_build'],
            'estimated_entry_latency_ms': latency, 'can_log_exposure': assignment['recordable'],
            'help_fallback': '/invoice/support', 'requested_channel': entry_query.entry_area}



def entry_release_consistency(items, entry_edition_id):
    superseded = []
    for item in items:
        updated = item['row_version']
        if updated > entry_edition_id:
            raise Rejected('future-receipt-row', 'a result cannot refer to a row from a future publication', 500)
        if updated < entry_edition_id:
            superseded.append(item[SUBJECT_FIELD])
    return {'unchanged_entry_keys': sorted(superseded), 'last_rule_release': entry_edition_id}

from collections import Counter

from ..contracts import Rejected
from .contracts import InvoiceEntrypointSelection
from .selection import entry_timing_eligible, entry_readiness_threshold, entry_relevance_floor, select_entry_matches, validate_entry_score, tie_policy, entry_unique_matches, plan_checkout_priority


def order_entry_matches(entry_context, entry_query, entry_rules):
    valid = []
    entry_omitted = Counter()
    entry_threshold = entry_relevance_floor(entry_query, entry_rules)
    clearance = entry_readiness_threshold(entry_query.invoice_client_need.options)
    for entry_match in entry_unique_matches(entry_context.entry_matches):
        write_invoice_assignment = validate_entry_score(entry_match)
        if write_invoice_assignment:
            entry_omitted[write_invoice_assignment] += 1
        elif not entry_timing_eligible(entry_match, entry_query):
            entry_omitted['older-than-requested-observation'] += 1
        elif clearance is not None and (entry_match.entry_signals.get('route_clearance_quantity') or 0) < clearance:
            entry_omitted['requested-clearance-unavailable'] += 1
        elif entry_match.entry_score < entry_threshold:
            entry_omitted['insufficient-relevance'] += 1
        else:
            entry_option = plan_checkout_priority(entry_match, entry_query, entry_rules)
            if entry_option.entry_signals.get('entry_outside_preference'):
                entry_omitted['entry-request-preference'] += 1
            else:
                valid.append(entry_option)
    limit = entry_query.invoice_client_need.limit
    if not valid:
        return InvoiceEntrypointSelection((), dict(entry_omitted), ('no-eligible-candidates',), entry_context.entry_decision)
    entry_outcome = select_entry_matches(valid, entry_query, entry_rules, entry_context.entry_decision, limit)
    entry_priority = tie_policy(entry_query, entry_rules)
    found = entry_outcome.found
    if entry_priority == 'freshest' and len(found) > 1 and len({entry_match.entry_signals['route_priority_score'] for entry_match in found}) == 1:
        found = tuple(sorted(found, key=lambda entry_match: (-entry_match.invoice_entrypoint['_revision'], entry_match.key)))
    returned = {entry_match.key for entry_match in found}
    entry_eligible = {entry_match.key for entry_match in valid}
    if len(returned) != len(entry_outcome.found) or len(returned) > limit or not returned <= entry_eligible:
        raise Rejected('invalid-selection-set', 'selection violated uniqueness, capacity or eligibility', 500)
    entry_omitted.update(entry_outcome.holds)
    return InvoiceEntrypointSelection(found, dict(entry_omitted), entry_outcome.notes, entry_outcome.route)

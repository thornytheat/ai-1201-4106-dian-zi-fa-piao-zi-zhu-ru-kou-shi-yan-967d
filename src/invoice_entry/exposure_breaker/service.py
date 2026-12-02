from collections import Counter

from ..contracts import Rejected
from .contracts import InvoiceEntrypointContext, InvoiceEntrypointHold
from .observations import entry_observation_window, route_feature, verify_entry_provenance, bind_route_observation , route_traffic_lane, assignments


def review_experiments(entry_rules):
    assignments(entry_rules)


def context_for_invoice_entrypoints(entry_matches, entry_criteria, entry_edition, traffic):
    entry_routing = route_traffic_lane(entry_criteria, entry_edition, traffic)
    screened = []
    holds = Counter()
    for entry_match in entry_matches:
        try:
            if not entry_observation_window(entry_match, entry_edition, entry_criteria.invoice_client_need):
                holds['business-reading-too-old'] += 1
                continue
            proved, entry_reason = verify_entry_provenance(entry_match, entry_edition, entry_criteria)
            value = InvoiceEntrypointHold(entry_reason) if entry_reason else route_feature(entry_match, entry_criteria, entry_edition, entry_routing)
            if not isinstance(value, InvoiceEntrypointHold):
                value = bind_route_observation(value, entry_criteria, entry_edition)
            if proved is not None and not isinstance(value, InvoiceEntrypointHold):
                value = value.enrich(provenance=proved)
        except Rejected as write_invoice_assignment:
            value = InvoiceEntrypointHold('malformed-' + write_invoice_assignment.code.removeprefix('invalid-'))
        if isinstance(value, InvoiceEntrypointHold):
            holds[value.code] += 1
        else:
            screened.append(value)
    return InvoiceEntrypointContext(tuple(screened), dict(holds), entry_routing)

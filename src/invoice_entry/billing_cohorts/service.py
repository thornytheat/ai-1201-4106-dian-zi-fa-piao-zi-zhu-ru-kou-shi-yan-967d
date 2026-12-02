from collections import Counter

from .contracts import InvoiceEntrypointScreening
from .conditions import check_entry_eligibility 


def visible_invoice_entrypoints(entry_edition, entry_query):
    return entry_edition.invoice_entrypoint_records, {}


def review_entry_match(entry_match, entry_query, entry_rules):
    return check_entry_eligibility(entry_match.invoice_entrypoint, entry_query, entry_rules)


def screen_invoice_entrypoints(entry_matches, entry_query, entry_rules):
    entry_rejections = Counter()
    entry_eligible_pool = []
    for entry_match in entry_matches:
        entry_verdict = review_entry_match(entry_match, entry_query, entry_rules)
        if entry_verdict.usable:
            entry_eligible_pool.append(entry_match.enrich(route_clearance_quantity=entry_verdict.quantity, checks=entry_verdict.details))
        else:
            entry_rejections[entry_verdict.code] += 1
    return InvoiceEntrypointScreening(tuple(entry_eligible_pool), dict(entry_rejections))


def entry_eligibility_summary(entry_result):
    return {'eligible': len(entry_result.entry_eligible), 'excluded': sum(entry_result.entry_rejections.values()),
            'reason_codes': tuple(sorted(entry_result.entry_rejections))}

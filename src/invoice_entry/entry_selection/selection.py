from collections import Counter
import math

from ..contracts import Rejected, finite, integer
from .contracts import InvoiceEntrypointSelection, InvoiceEntrypointMerit


def top(entry_scored):
    return sorted(entry_scored, key=lambda entry_entry: (-entry_entry[0], entry_entry[1].key))


def entry_unique_matches(entry_matches):
    lookup = {}
    for entry_match in entry_matches:
        previous = lookup.get(entry_match.key)
        if previous is None or entry_match.entry_score > previous.entry_score:
            lookup[entry_match.key] = entry_match
    return list(lookup.values())


def quality(entry_match):
    relevant = InvoiceEntrypointMerit.of(entry_match)
    return (relevant.relevance / (1 + relevant.relevance), relevant.situation,
            math.log1p(relevant.available) / 7)


def scaled(entry_score, entry_match):
    return entry_match.enrich(route_priority_score=round(entry_score, 8))


def label(invoice_entrypoint, key, default):
    raw = invoice_entrypoint.get(key, default)
    return raw if isinstance(raw, str) and raw.strip() else default


def validate_entry_score(entry_match):
    if isinstance(entry_match.entry_score, bool) or not isinstance(entry_match.entry_score, (int, float)) or not math.isfinite(entry_match.entry_score) or entry_match.entry_score < 0:
        return 'invalid-relevance'
    strength = entry_match.entry_signals.get('route_observed_value')
    if isinstance(strength, bool) or not isinstance(strength, (int, float)) or not math.isfinite(strength):
        return 'unusable-context-value'
    return None


def tie_policy(entry_query, entry_rules):
    preference = entry_query.invoice_client_need.options.get('tie_priority', 'stable-id')
    if preference not in ('stable-id', 'freshest'):
        raise Rejected('invalid-tie-priority', 'tie_priority must specify stable-id or freshest')
    return preference


def entry_relevance_floor(entry_query, entry_rules):
    if 'minimum_relevance' not in entry_query.invoice_client_need.options:
        return 0.0
    return finite(entry_query.invoice_client_need.options['minimum_relevance'], 'minimum_relevance', 0, 1_000_000)


def select_entry_matches(entry_matches, entry_query, entry_rules, entry_routing, limit):
    capabilities = entry_query.invoice_client_need.options.get('channels', [])
    if not isinstance(capabilities, list) or any(not isinstance(value, str) for value in capabilities):
        raise Rejected('invalid-channels', 'client channels must be a list of names')
    build = integer(entry_query.invoice_client_need.options.get('client_build', 200), 'client_build', maximum=1_000_000)
    options, entry_rejections = {}, Counter()
    for channel in entry_matches:
        slug = channel.invoice_entrypoint['channel']
        if capabilities and slug not in capabilities:
            entry_rejections['entry-client-unsupported'] += 1
            continue
        introduced = finite(channel.invoice_entrypoint.get('minimum_app_build'), 'minimum_app_build', 0, 200)
        if introduced > build:
            entry_rejections['entry-version-unsupported'] += 1
            continue
        entry_record = channel.entry_signals.get('estimated_latency_ms')
        boost = 1 / (1 + entry_record / 1000) if entry_record is not None else 0
        options.setdefault(channel.invoice_entrypoint['variant'], []).append((channel.entry_score + boost / 3, channel))
    selected = entry_routing['variant']
    entry_ready = options.get(selected, [])
    event = dict(entry_routing)
    if not entry_ready:
        entry_ready = options.get('control', [])
        if selected != 'control':
            event |= {'variant': 'control', 'reason': 'challenger-unavailable', 'recordable': False}
    if not entry_ready:
        return InvoiceEntrypointSelection((), dict(entry_rejections), ('no-compatible-invoice-entry',), event | {'recordable': False})
    award, champion = top(entry_ready)[0]
    return InvoiceEntrypointSelection((scaled(award, champion),), dict(entry_rejections), ('client-build-and-experiment',), event)


def plan_checkout_priority(entry_match, entry_query, entry_rules):
    entry_recorded = entry_match.entry_signals.get('estimated_latency_ms')
    if entry_recorded is None:
        return entry_match
    preference = entry_query.invoice_client_need.options.get('plan_checkout_preference')
    if preference is None:
        return entry_match
    wanted = finite(preference, 'plan_checkout_preference', 0, 1_000_000)
    direction = 1
    deviation = direction * (entry_recorded - wanted)
    if deviation > 0:
        return entry_match.enrich(entry_outside_preference=True)
    relative = min(1.0, -deviation / max(1, wanted))
    return entry_match.enrich(entry_outside_preference=False,
                      entry_relative_preference=round(relative, 4))



def entry_timing_eligible(entry_record, entry_criteria):
    latest = entry_criteria.invoice_client_need.options.get('entry_computed_after')
    if latest is None:
        return True
    entry_threshold = integer(latest, 'entry_computed_after', entry_minimum=1)
    if entry_threshold > entry_criteria.invoice_client_need.entry_as_of:
        raise Rejected('future-ranking-cutoff', 'ranking freshness cutoff cannot be after the request')
    entry_stamp = entry_record.invoice_entrypoint.get('plan_checkout_updated_at')
    if not isinstance(entry_stamp, int):
        return False
    entry_observed = integer(entry_stamp, 'plan_checkout_updated_at')
    return entry_threshold <= entry_observed <= entry_criteria.invoice_client_need.entry_as_of


def entry_readiness_threshold(options):
    value = options.get('entry_minimum_clearance')
    if value is None:
        return None
    return finite(value, 'entry_minimum_clearance', 0, 100_000)

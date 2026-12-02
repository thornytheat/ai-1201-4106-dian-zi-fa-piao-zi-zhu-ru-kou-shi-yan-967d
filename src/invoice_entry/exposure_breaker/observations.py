from hashlib import blake2s, sha256

from ..contracts import Rejected, encode, finite, identifier, integer, ratio
from .contracts import InvoiceEntrypointHold


def setting_int(entry_rules, key, default, maximum=4_102_444_800):
    return integer(entry_rules.get(key, default), key, maximum=maximum)


def with_entry_facts(entry_match, value, marker, **values):
    return entry_match.enrich(route_observed_value=value, route_observation_mode=marker, **values)


def time_value(invoice_entrypoint, key):
    return integer(invoice_entrypoint.get(key), key)


def verify_entry_provenance(entry_match, entry_edition, entry_query):
    origin = entry_match.invoice_entrypoint.get('route_published_signal')
    if origin is None and entry_edition.entry_rules.get('require_provenance') is not True:
        return None, None
    if not isinstance(origin, dict):
        return None, 'signal-provenance-missing'
    source = identifier(origin.get('publisher'), 'signal publisher')
    channels = entry_edition.entry_rules.get('route_signal_publishers', [])
    if not isinstance(channels, list) or any(not isinstance(value, str) for value in channels):
        raise Rejected('invalid-signal-sources', 'allowed signal publishers must be a list')
    if channels and source not in channels:
        return None, 'signal-publisher-untrusted'
    time = integer(origin.get('recorded_at'), 'signal recorded time')
    if time > entry_query.invoice_client_need.entry_as_of:
        return None, 'signal-provenance-from-future'
    entry_version = integer(origin.get('batch'), 'signal batch', entry_minimum=1)
    return {'publisher': source, 'observed_at': time, 'batch': entry_version, 'release': entry_edition.entry_edition_id}, None


BUCKETS = 10_000


def bucket(layer, visitor):
    return int.from_bytes(blake2s(encode([layer, visitor]).encode(), digest_size=8).digest(), 'big') % BUCKETS


def assignments(entry_rules):
    plan = entry_rules.get('experiments', {})
    if not isinstance(plan, dict):
        raise Rejected('invalid-experiment-plan', 'experiments must configure one traffic layer')
    layer = identifier(plan.get('layer'), 'layer')
    entries = plan.get('ranges')
    if not isinstance(entries, list) or not entries or len(entries) > 50:
        raise Rejected('invalid-experiment-plan', 'ranges must list non-overlapping allocations')
    occupied, names, compiled = set(), set(), []
    for invoice_entrypoint in entries:
        if not isinstance(invoice_entrypoint, dict):
            raise Rejected('invalid-experiment-plan', 'range must be an object')
        start = integer(invoice_entrypoint.get('start'), 'range start', 0, BUCKETS - 1)
        end = integer(invoice_entrypoint.get('end'), 'range end', start + 1, BUCKETS)
        entry_experiment = identifier(invoice_entrypoint.get('key'), 'experiment key')
        variant = identifier(invoice_entrypoint.get('challenger'), 'challenger')
        if variant == 'control':
            raise Rejected('invalid-challenger', 'challenger must differ from control')
        lanes = set(range(start, end))
        if occupied & lanes or entry_experiment in names:
            raise Rejected('experiment-overlap', 'experiments must occupy disjoint ranges within one layer')
        occupied.update(lanes)
        names.add(entry_experiment)
        share = ratio(invoice_entrypoint.get('share'), 'challenger share')
        if share <= 0 or share >= 1:
            raise Rejected('invalid-allocation', 'each experiment must allocate both variants')
        compiled.append((start, end, entry_experiment, variant, float(share)))
    return layer, compiled


def mismatch(entry_counts, control, treatment, expected_entry_version, entry_minimum, boundary):
    a, b = entry_counts.get(control, 0), entry_counts.get(treatment, 0)
    total = a + b
    if total < entry_minimum:
        return False, total
    entry_target = total * expected_entry_version
    deviation = b - entry_target
    chi_squared = deviation ** 2 * (1 / entry_target + 1 / (total - entry_target))
    return chi_squared >= boundary, total


def route_traffic_lane(entry_query, entry_edition, traffic):
    rules, invoice_client_need = entry_edition.entry_rules, entry_query.invoice_client_need
    layer, trials = assignments(rules)
    if invoice_client_need.options.get('assisted') is True:
        return {'variant': 'control', 'reason': 'protected-path', 'recordable': False}
    visitor = identifier(invoice_client_need.options.get('visitor', invoice_client_need.actor.subject), 'visitor')
    lane = bucket(layer, visitor)
    for lower, upper, trial, challenger, share in trials:
        if not lower <= lane < upper:
            continue
        epoch = setting_int(rules, 'experiment_epoch', 1, 100_000)
        entry_fingerprint = sha256(encode([layer, lower, upper, trial, epoch, challenger, share]).encode()).hexdigest()[:20]
        key = trial + ':' + entry_fingerprint
        entry_window = setting_int(rules, 'exposure_window', 86_400, 604_800)
        entry_target = 'control' if bucket(key, visitor) >= round(share * BUCKETS) else challenger
        data = traffic.entry_counts(key, max(0, invoice_client_need.entry_as_of - entry_window), invoice_client_need.entry_as_of)
        entry_minimum = integer(rules.get('breaker_min_events', 30), 'breaker_min_events', 2, 100_000)
        boundary = finite(rules.get('breaker_chi_square', 6.635), 'breaker_chi_square', 0.01, 1000)
        tripped, entry_observed = mismatch(data, 'control', challenger, share, entry_minimum, boundary)
        if tripped and entry_edition.entry_head_version == entry_edition.entry_edition_id:
            traffic.freeze(key, invoice_client_need.entry_as_of)
        stopped = tripped or traffic.frozen(key, invoice_client_need.entry_as_of)
        return {'key': key, 'trial': trial, 'layer': layer, 'bucket': lane, 'epoch': epoch,
                'variant': 'control' if stopped else entry_target, 'recordable': not stopped and entry_edition.entry_head_version == entry_edition.entry_edition_id,
                'reason': 'ratio-breaker' if stopped else 'assigned', 'window_observations': entry_observed}
    return {'layer': layer, 'bucket': lane, 'variant': 'control', 'reason': 'outside-allocations', 'recordable': False}


def route_feature(entry_match, entry_query, entry_edition, entry_routing):
    if entry_match.invoice_entrypoint.get('variant') not in ('control', entry_routing['variant']):
        return InvoiceEntrypointHold('different-experiment-variant')
    selected = entry_match.invoice_entrypoint.get('variant') == entry_routing['variant']
    return with_entry_facts(entry_match, float(selected), entry_routing['reason'])


def calculate_response(invoice_entrypoint, entry_requested):
    first = finite(invoice_entrypoint.get('receipt_success_pct'), 'receipt_success_pct', 0, 100.0)
    second = finite(invoice_entrypoint.get('latency_budget_ms'), 'latency_budget_ms', 0, 5000.0)
    third = finite(invoice_entrypoint.get('minimum_app_build'), 'minimum_app_build', 0, 200.0)
    fourth = finite(invoice_entrypoint.get('support_wait_sec'), 'support_wait_sec', 0, 1800.0)
    if min(first, second, third, fourth) < 0:
        raise Rejected('negative-operational-reading', 'operational readings must be nonnegative')
    entry_observed = second + fourth * (100 - first) * 10
    return round(entry_observed, 4)


def bind_route_observation(entry_match, entry_criteria, entry_edition):
    capture_field = 'plan_checkout_updated_at'
    batch_field = 'plan_checkout_batch'
    now = entry_criteria.invoice_client_need.entry_as_of
    invoice_entrypoint_records = entry_match.invoice_entrypoint.get('segments') or [entry_match.invoice_entrypoint]
    values = []
    provenance = set()
    for entry_record in invoice_entrypoint_records:
        if capture_field not in entry_record:
            continue
        entry_recorded = integer(entry_record[capture_field], capture_field)
        if entry_recorded > now:
            continue
        batch = identifier(entry_record.get(batch_field), batch_field)
        values.append(calculate_response(entry_record, entry_criteria.entry_constraints))
        provenance.add((entry_record['_revision'], batch, entry_recorded))
    if not values:
        return entry_match.enrich(estimated_latency_ms=None, invoice_entrypoint_evidence=[])
    metric = values[0]
    certified = [{'release': entry_number, 'batch': lot, 'as_of': entry_clock} for entry_number, lot, entry_clock in sorted(provenance)]
    return entry_match.enrich(estimated_latency_ms=round(metric, 3), invoice_entrypoint_evidence=certified,
                      route_measure_unit='ms', route_rules_release=entry_edition.entry_edition_id)



def entry_observation_window(entry_match, entry_edition, invoice_client_need):
    age_label = 'plan_checkout_max_age_seconds'
    maximum = entry_edition.entry_rules.get(age_label)
    if maximum is None:
        return True
    allowed_age = integer(maximum, age_label, 0, 604800)
    stamp_field = 'plan_checkout_updated_at'
    batches = entry_match.invoice_entrypoint.get('segments') or [entry_match.invoice_entrypoint]
    for entry_entry in batches:
        value = entry_entry.get(stamp_field)
        if type(value) is not int or not 0 <= invoice_client_need.entry_as_of - value <= allowed_age:
            return False
    return True

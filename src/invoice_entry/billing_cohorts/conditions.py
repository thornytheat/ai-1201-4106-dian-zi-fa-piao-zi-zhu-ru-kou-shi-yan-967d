from ..contracts import Rejected, finite, identifier, integer, words
from .contracts import InvoiceEntrypointClearance


def row_status(invoice_entrypoint, entry_query):
    if invoice_entrypoint.get('entry_status') != 'open':
        return 'closed-record' if invoice_entrypoint.get('entry_status') in ('closed', 'paused', 'withdrawn') else 'malformed-state'
    entry_begin = integer(invoice_entrypoint.get('invoice_entrypoint_live_from'), 'invoice_entrypoint_live_from')
    end = integer(invoice_entrypoint.get('invoice_entrypoint_live_until'), 'invoice_entrypoint_live_until')
    if entry_begin >= end:
        return 'invalid-effective-window'
    if not entry_begin <= entry_query.invoice_client_need.entry_as_of < end:
        return 'outside-effective-window'
    if invoice_entrypoint.get('area') != entry_query.entry_area and invoice_entrypoint.get('area') != '*':
        return 'out-of-area'
    if entry_query.required:
        entry_recorded = {value.casefold() for value in words(invoice_entrypoint.get('invoice_entrypoint_facets'), 'invoice_entrypoint_facets')}
        if not entry_query.required <= entry_recorded:
            return 'missing-requested-tag'
    flags = words(invoice_entrypoint.get('invoice_entrypoint_restrictions', []), 'invoice_entrypoint_restrictions')
    if 'suspended' in flags:
        return 'suspended-record'
    if 'administrative-hold' in flags:
        return 'administrative-hold'
    return None


def check_entry_eligibility(invoice_entrypoint, entry_query, entry_rules):
    try:
        failure = row_status(invoice_entrypoint, entry_query)
        if failure:
            return InvoiceEntrypointClearance(failure)
        holds = review_holds(invoice_entrypoint, entry_query, entry_rules)
        if holds:
            return InvoiceEntrypointClearance('operator-hold', details=holds)
        protection = clearance_record(invoice_entrypoint, entry_query, entry_rules)
        if protection:
            return InvoiceEntrypointClearance(protection)
        entry_constraints = inspect_entry_requirements(invoice_entrypoint, entry_query.entry_constraints)
        if entry_constraints:
            return InvoiceEntrypointClearance('outside-entry-measurements', details=entry_constraints)
        return entry_conditions(invoice_entrypoint, entry_query, entry_rules)
    except Rejected as error:
        return InvoiceEntrypointClearance('malformed-' + error.code.removeprefix('invalid-'))


def request_flag(options, name):
    value = options.get(name, False)
    if type(value) is not bool:
        raise Rejected('invalid-boolean', f'{name} must be boolean')
    return value


def served_capacity(invoice_entrypoint, total_label, deduction_labels):
    stock = integer(invoice_entrypoint.get(total_label), total_label, maximum=100_000)
    deductions = tuple(integer(invoice_entrypoint.get(label, 0), label, maximum=100_000) for label in deduction_labels)
    if sum(deductions) > stock:
        return None
    return stock - sum(deductions)


def review_holds(invoice_entrypoint, entry_query, entry_rules):
    holds = invoice_entrypoint.get('invoice_entrypoint_holds', [])
    if not isinstance(holds, list) or len(holds) > 64:
        raise Rejected('invalid-review-holds', 'review_holds must list time-bounded holds')
    entry_active = []
    for entry_entry in holds:
        if not isinstance(entry_entry, dict):
            raise Rejected('invalid-review-hold', 'review hold must be an object')
        start = integer(entry_entry.get('from'), 'review hold start')
        until = integer(entry_entry.get('until'), 'review hold end')
        if start >= until:
            raise Rejected('invalid-review-hold', 'invalid review hold interval')
        code = identifier(entry_entry.get('code'), 'review hold code')
        scope = entry_entry.get('audience', 'all')
        if scope not in ('all', 'public', 'operators'):
            raise Rejected('invalid-review-hold', 'unrecognized review hold audience')
        operator = entry_query.invoice_client_need.actor.administrator
        applicable = scope == 'all' or (scope == 'operators' and operator) or (scope == 'public' and not operator)
        if applicable and start <= entry_query.invoice_client_need.entry_as_of < until:
            entry_active.append(code)
    return tuple(sorted(set(entry_active)))


def clearance_record(invoice_entrypoint, entry_query, entry_rules):
    wanted = entry_rules.get('clearance_version')
    if wanted is None:
        return None
    required = integer(wanted, 'clearance_version', entry_minimum=1, maximum=10_000)
    entry_stamp = invoice_entrypoint.get('invoice_entrypoint_approval')
    if not isinstance(entry_stamp, dict) or entry_stamp.get('schema') != required:
        return 'clearance-version-unavailable'
    write_invoice_assignment = integer(entry_stamp.get('issued'), 'clearance issue time')
    expiry = integer(entry_stamp.get('expires'), 'clearance expiry time')
    if not write_invoice_assignment <= entry_query.invoice_client_need.entry_as_of < expiry:
        return 'clearance-expired'
    issuers = words(entry_rules.get('clearance_issuers', []), 'clearance_issuers')
    if issuers and entry_stamp.get('issuer') not in issuers:
        return 'clearance-issuer-unrecognized'
    return None


def entry_conditions(invoice_entrypoint, entry_query, entry_rules):
    group = entry_query.invoice_client_need.options.get('cohort', 'general')
    if not isinstance(group, str) or not group:
        return InvoiceEntrypointClearance('invalid-visitor-cohort')
    supported = words(invoice_entrypoint.get('cohorts', []), 'cohorts')
    excluded = words(invoice_entrypoint.get('cohort_denies', []), 'cohort_denies')
    if group in excluded or ('*' not in supported and group not in supported):
        return InvoiceEntrypointClearance('excluded-visitor-cohort')
    channel = invoice_entrypoint.get('channel')
    if not isinstance(channel, str) or not channel:
        return InvoiceEntrypointClearance('unconfigured-channel')
    if invoice_entrypoint.get('variant') != 'control' and (request_flag(entry_query.invoice_client_need.options, 'assisted') or invoice_entrypoint.get('experiment_safe') is not True):
        return InvoiceEntrypointClearance('protected-customer-path')
    return InvoiceEntrypointClearance(details=('allowed-channel', channel))


CLIENT_MEASURES = {'receipt_success_pct': (100.0, 'min'), 'latency_budget_ms': (5000.0, 'max'), 'minimum_app_build': (200.0, 'max'), 'support_wait_sec': (1800.0, 'max')}


def inspect_entry_requirements(entry_option, entry_requirements):
    failed = []
    for field, bound in entry_requirements.items():
        entry_width, direction = CLIENT_MEASURES[field]
        measured = finite(entry_option.get(field), field, 0, entry_width)
        if direction == 'min' and measured < bound:
            failed.append(field)
        if direction == 'max' and measured > bound:
            failed.append(field)
    return tuple(failed)

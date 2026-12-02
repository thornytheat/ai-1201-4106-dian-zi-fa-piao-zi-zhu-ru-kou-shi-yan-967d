from dataclasses import dataclass, field

from ..contracts import InvoiceClientNeed, Rejected, finite, words

AREA = 'channel'


@dataclass(frozen=True)
class Token:
    text: str
    start: int
    end: int


@dataclass(frozen=True)
class InvoiceClientNeedQuery:
    invoice_client_need: InvoiceClientNeed
    entry_terms: tuple[str, ...]
    entry_area: str
    entry_minimum: float
    required: frozenset[str]
    entry_changes: tuple[dict, ...] = ()
    endpoints: tuple[str, ...] = ()
    followup: bool = False
    write_invoice_assignment: str | None = None
    entry_constraints: dict[str, float] = field(default_factory=dict)


@dataclass
class InvoiceClientNeedDraft:
    text: str
    entry_area: str
    entry_minimum: float
    entry_terms: tuple[str, ...] = ()
    entry_changes: list[dict] = field(default_factory=list)
    endpoints: tuple[str, ...] = ()
    followup: bool = False
    write_invoice_assignment: str | None = None


def start(invoice_client_need, rules):
    entry_chosen = invoice_client_need.options.get(AREA, rules.get('channel_default', ''))
    if not isinstance(entry_chosen, str) or len(entry_chosen.strip()) > 64:
        raise Rejected('invalid-area', f'{AREA} must be a short string')
    entry_minimum = finite(invoice_client_need.options.get('minimum', 0), 'minimum', maximum=100_000)
    required = words(invoice_client_need.options.get('invoice_client_need_requires', []), 'invoice_client_need_requires')
    return InvoiceClientNeedDraft(invoice_client_need.text, entry_chosen.strip().casefold(), entry_minimum), frozenset(tag.casefold() for tag in required)


def review_areas(entry_rules):
    areas = entry_rules.get('channel_coverage', [])
    if not isinstance(areas, list) or len(areas) > 100:
        raise Rejected('invalid-areas', 'areas must be a bounded list')
    normal = [value.strip().casefold() for value in words(areas, 'channel_coverage')]
    if len(set(normal)) != len(normal) or any(len(value) > 64 for value in normal):
        raise Rejected('invalid-areas', 'area names must be distinct after normalization')
    if areas != normal:
        raise Rejected('invalid-areas', 'published areas must use their canonical lowercase names')
    default = entry_rules.get('channel_default', '')
    if normal and default not in normal:
        raise Rejected('invalid-default-area', 'default_area must belong to published coverage')
    return normal


def allow_required_terms(required, entry_rules):
    if 'invoice_client_need_allowed_facets' not in entry_rules:
        return
    allowed = {tag.casefold() for tag in words(entry_rules['invoice_client_need_allowed_facets'], 'invoice_client_need_allowed_facets')}
    if not required <= allowed:
        raise Rejected('invalid-required-tag', 'one or more constraints are outside this catalog')


INVOICE_CLIENT_NEED = {'receipt_success_pct': (100.0, 'min'), 'latency_budget_ms': (5000.0, 'max'), 'minimum_app_build': (200.0, 'max'), 'support_wait_sec': (1800.0, 'max')}


def read_invoice_client_need(options):
    entry_payload = options.get('invoice_client_need', {})
    if not isinstance(entry_payload, dict):
        raise Rejected('invalid-entry-requirements', 'supply requirements as named measurements')
    unknown = entry_payload.keys() - INVOICE_CLIENT_NEED.keys()
    if unknown:
        raise Rejected('unsupported-entry-measurement', 'unrecognized measures: ' + ', '.join(sorted(unknown)))
    return {name: finite(value, name, maximum=INVOICE_CLIENT_NEED[name][0])
            for name, value in entry_payload.items()}

from dataclasses import dataclass, field

from ..contracts import InvoiceEntrypointMatch


@dataclass(frozen=True)
class InvoiceEntrypointSelection:
    found: tuple[InvoiceEntrypointMatch, ...]
    holds: dict[str, int] = field(default_factory=dict)
    notes: tuple[str, ...] = ()
    route: dict = field(default_factory=dict)


@dataclass(frozen=True)
class InvoiceEntrypointMerit:
    relevance: float
    situation: float
    available: float

    @classmethod
    def of(cls, entry_match):
        return cls(entry_match.entry_score, entry_match.entry_signals['route_observed_value'], entry_match.entry_signals.get('route_clearance_quantity') or 0.0)

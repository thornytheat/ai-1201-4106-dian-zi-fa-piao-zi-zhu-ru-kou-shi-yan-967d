from dataclasses import dataclass, field

from ..contracts import InvoiceEntrypointMatch


@dataclass(frozen=True)
class InvoiceEntrypointContext:
    entry_matches: tuple[InvoiceEntrypointMatch, ...]
    held: dict[str, int]
    entry_decision: dict = field(default_factory=dict)


@dataclass(frozen=True)
class InvoiceEntrypointReading:
    value: float
    observed_at: int
    entry_version: int
    marker: str


@dataclass(frozen=True)
class InvoiceEntrypointHold:
    code: str

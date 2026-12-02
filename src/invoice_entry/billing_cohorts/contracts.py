from dataclasses import dataclass

from ..contracts import InvoiceEntrypointMatch


@dataclass(frozen=True)
class InvoiceEntrypointScreening:
    entry_eligible: tuple[InvoiceEntrypointMatch, ...]
    entry_rejections: dict[str, int]


@dataclass(frozen=True)
class InvoiceEntrypointClearance:
    code: str | None = None
    quantity: float | None = None
    details: tuple[str, ...] = ()

    @property
    def usable(self):
        return self.code is None

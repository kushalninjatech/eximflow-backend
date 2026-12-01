"""An invoice's balance with credit and debit notes (ADR 0102). Pure, Decimal only.

    adjusted    = total + debited - credited       what the buyer owes in all
    outstanding = adjusted - settled               what is still to come in

An issued invoice is `open` (nothing settled), `partially_paid`, `paid` (nothing outstanding and
money settled some of it) or `credited` (nothing outstanding, settled by notes alone).
"""

from __future__ import annotations

from dataclasses import dataclass, replace
from decimal import Decimal

from app.core.payment_constants import InvoiceStatus
from app.services.payments.money import ZERO, ensure_decimal


@dataclass(frozen=True)
class Balance:
    total: Decimal
    debited: Decimal = ZERO
    credited: Decimal = ZERO
    settled: Decimal = ZERO

    def __post_init__(self) -> None:
        for value in (self.total, self.debited, self.credited, self.settled):
            ensure_decimal(value)

    @property
    def adjusted(self) -> Decimal:
        return self.total + self.debited - self.credited

    @property
    def outstanding(self) -> Decimal:
        return self.adjusted - self.settled

    @property
    def valid(self) -> bool:
        """The invariant the database CHECKs enforce."""
        return (
            self.total > 0
            and self.debited >= 0
            and self.credited >= 0
            and self.settled >= 0
            and self.outstanding >= 0
        )

    def status(self) -> InvoiceStatus:
        """The status of an issued invoice with this balance."""
        if self.outstanding == 0:
            return InvoiceStatus.PAID if self.settled > 0 else InvoiceStatus.CREDITED
        return InvoiceStatus.PARTIALLY_PAID if self.settled > 0 else InvoiceStatus.OPEN

    def with_note(self, *, credit: Decimal = ZERO, debit: Decimal = ZERO) -> Balance:
        """The balance after notes change by these (signed) amounts."""
        return replace(self, credited=self.credited + credit, debited=self.debited + debit)

    def with_settlement(self, delta: Decimal) -> Balance:
        return replace(self, settled=self.settled + delta)

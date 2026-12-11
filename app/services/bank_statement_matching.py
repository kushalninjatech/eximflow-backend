"""Matching a bank-statement debit to a recorded outgoing payment (#258, ADR 0374). Pure.

A payment fits a line when it is in the line's currency and the line's amount equals the payment's
amount, or differs from it by no more than the payment's recorded bank charges; or when the
account was debited in the line's currency (ADR 0122 §1) and the converted amount equals the
line's. Suggestions also need the payment date within five days of the line's value date; a
bank reference shared with the line's references ranks a payment higher. Suggestions only: a
person confirms.
"""

from __future__ import annotations

import re
import uuid
from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from datetime import date
from decimal import Decimal
from typing import Final

from app.core.bank_statement_constants import DATE_WINDOW, MatchReason

CURRENCY_MISMATCH: Final = "match_currency_mismatch"
AMOUNT_MISMATCH: Final = "match_amount_mismatch"
MIN_REFERENCE_LENGTH: Final = 4
MAX_SUGGESTIONS: Final = 10

_BASE_SCORE: Final[dict[MatchReason, Decimal]] = {
    MatchReason.AMOUNT_EXACT: Decimal("0.55"),
    MatchReason.AMOUNT_WITH_CHARGES: Decimal("0.50"),
    MatchReason.AMOUNT_CONVERTED: Decimal("0.50"),
}
_REFERENCE_SCORE: Final = Decimal("0.25")
_DATE_SCORE: Final = Decimal("0.20")
_DATE_STEP: Final = Decimal("0.02")


@dataclass(frozen=True)
class LineFacts:
    amount: Decimal
    currency: str
    value_date: date
    references: tuple[str, ...] = ()


@dataclass(frozen=True)
class PaymentFacts:
    id: uuid.UUID
    amount: Decimal
    currency: str
    payment_date: date
    bank_charges: Decimal | None = None
    converted_amount: Decimal | None = None
    converted_currency: str | None = None
    bank_reference: str | None = None


@dataclass(frozen=True)
class Fit:
    reasons: tuple[MatchReason, ...]
    score: float


def amount_fit(line: LineFacts, payment: PaymentFacts) -> MatchReason | str:
    """The amount reason when the payment fits the line, else the error code to answer with."""
    if line.currency == payment.currency:
        charges = payment.bank_charges or Decimal(0)
        if line.amount == payment.amount:
            return MatchReason.AMOUNT_EXACT
        if payment.amount - charges <= line.amount <= payment.amount + charges:
            return MatchReason.AMOUNT_WITH_CHARGES
        return AMOUNT_MISMATCH
    if payment.converted_currency == line.currency:
        return (
            MatchReason.AMOUNT_CONVERTED
            if payment.converted_amount == line.amount
            else AMOUNT_MISMATCH
        )
    return CURRENCY_MISMATCH


def _normal(text: str) -> str:
    return re.sub(r"[^A-Z0-9]", "", text.upper())


def reference_shared(line: LineFacts, payment: PaymentFacts) -> bool:
    if not payment.bank_reference:
        return False
    wanted = _normal(payment.bank_reference)
    if len(wanted) < MIN_REFERENCE_LENGTH:
        return False
    return any(wanted in _normal(ref) for ref in line.references if ref)


def days_apart(line: LineFacts, payment: PaymentFacts) -> int:
    return abs((line.value_date - payment.payment_date).days)


def fit(line: LineFacts, payment: PaymentFacts) -> Fit | None:
    """How well `payment` fits `line` for a suggestion, or None when it does not fit at all."""
    amount = amount_fit(line, payment)
    if not isinstance(amount, MatchReason):
        return None
    days = days_apart(line, payment)
    if days > DATE_WINDOW.days:
        return None
    reasons = [amount, MatchReason.DATE_WITHIN_5_DAYS]
    score = _BASE_SCORE[amount] + _DATE_SCORE - _DATE_STEP * days
    if reference_shared(line, payment):
        reasons.append(MatchReason.BANK_REF_IN_REMITTANCE)
        score += _REFERENCE_SCORE
    return Fit(tuple(reasons), float(min(score, Decimal(1)).quantize(Decimal("0.01"))))


def rank(line: LineFacts, payments: Iterable[PaymentFacts]) -> Sequence[tuple[PaymentFacts, Fit]]:
    """The fitting payments, best first (then nearest in date, then earliest dated)."""
    fits = [(p, f) for p in payments if (f := fit(line, p)) is not None]
    fits.sort(key=lambda pf: (-pf[1].score, days_apart(line, pf[0]), pf[0].payment_date))
    return fits[:MAX_SUGGESTIONS]

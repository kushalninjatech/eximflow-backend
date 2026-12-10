"""The arithmetic of an insurance declaration (ADR 0354, "Declarations"). Pure: no database, no
clock, `Decimal` only. Every figure is in the policy currency and rounded once, half up, to that
currency's minor unit (ADR 0023): the CIF basis is a sum of amounts already at the minor unit, the
insured value is rounded from the CIF basis, the premium from the insured value.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date, timedelta
from decimal import Decimal
from typing import Final

from app.core.shipment_constants import IncotermCode
from app.services.payments.money import round_money

# Terms whose price leaves out the main carriage: the freight is added to reach the CIF basis. For
# every other term (C- and D-terms) the invoice already includes it.
FREIGHT_EXCLUDED: Final = frozenset(
    {IncotermCode.EXW, IncotermCode.FCA, IncotermCode.FAS, IncotermCode.FOB}
)
_HUNDRED: Final = Decimal(100)


@dataclass(frozen=True)
class Declared:
    cif: Decimal
    insured: Decimal
    premium: Decimal


def needs_freight(incoterm: IncotermCode) -> bool:
    return incoterm in FREIGHT_EXCLUDED


def cif_basis(
    incoterm: IncotermCode, invoice: Decimal, freight: Decimal | None, currency: str
) -> Decimal:
    """The invoice value, plus the freight when the term excludes the main carriage. A freight
    sent under a term that includes it is already in the invoice and is not added again."""
    if needs_freight(incoterm):
        if freight is None:
            raise ValueError(f"{incoterm.value} needs the freight amount")
        return round_money(invoice + freight, currency)
    return round_money(invoice, currency)


def declare(
    *,
    incoterm: IncotermCode,
    invoice: Decimal,
    freight: Decimal | None,
    currency: str,
    uplift_pct: Decimal,
    rate_pct: Decimal,
    min_premium: Decimal | None,
) -> Declared:
    """`insured = cif x (1 + uplift/100)`, `premium = max(insured x rate/100, min premium)`."""
    cif = cif_basis(incoterm, invoice, freight, currency)
    insured = round_money(cif * (1 + uplift_pct / _HUNDRED), currency)
    premium = round_money(insured * rate_pct / _HUNDRED, currency)
    if min_premium is not None:
        premium = max(premium, round_money(min_premium, currency))
    return Declared(cif=cif, insured=insured, premium=premium)


def deadline(departure: date, declare_within_days: int) -> date:
    """The last day the declaration may be made without being late."""
    return departure + timedelta(days=declare_within_days)


def is_late(declared_on: date, departure: date, declare_within_days: int) -> bool:
    """Late when made after `departure + declare_within_days` (the day itself is on time)."""
    return declared_on > deadline(departure, declare_within_days)

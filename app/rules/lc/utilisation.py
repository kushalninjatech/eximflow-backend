"""How much of an LC is drawn and what is left (ADR 0099 §6; LC-03e). Pure.

UCP 600 art. 30 (ICC text checked 2026-12-01): 39A gives the tolerance explicitly; without one
and with partial shipments not allowed, a drawing up to 5 % less than the amount is still a full
drawing (30(c)). "About"/"approximately" (30(a), 10 %) arrive as a 39A tolerance when the bank
states them; the text of 32B/45A is not interpreted here.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date
from decimal import Decimal

from app.core.rules_constants import ShipmentTerm
from app.validators.arithmetic import round_money

ART_30C_PCT = Decimal(5)


@dataclass(frozen=True)
class Utilisation:
    maximum: Decimal  # amount plus the + tolerance
    minimum_full: Decimal  # the least a single full drawing may be
    drawn: Decimal
    settled: Decimal
    balance: Decimal  # maximum - drawn (never below zero)
    utilised_pct: Decimal


def utilisation(
    *,
    amount: Decimal,
    currency: str,
    tolerance_plus_pct: Decimal,
    tolerance_minus_pct: Decimal,
    partial_shipments: ShipmentTerm | None,
    drawn: Decimal,
    settled: Decimal,
) -> Utilisation:
    maximum = round_money(amount * (Decimal(100) + tolerance_plus_pct) / Decimal(100), currency)
    minus = tolerance_minus_pct
    if not tolerance_plus_pct and not minus and partial_shipments is ShipmentTerm.NOT_ALLOWED:
        minus = ART_30C_PCT
    minimum = round_money(amount * (Decimal(100) - minus) / Decimal(100), currency)
    balance = max(maximum - drawn, Decimal(0))
    pct = (drawn * Decimal(100) / amount).quantize(Decimal("0.01")) if amount else Decimal(0)
    return Utilisation(maximum, minimum, drawn, settled, balance, pct)


def days_until(on: date | None, today: date) -> int | None:
    return (on - today).days if on is not None else None

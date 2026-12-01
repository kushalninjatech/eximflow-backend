"""Structured payment terms (SET-10; ADR 0078): validation of the components and their wording.

A term is a list of components whose percentages add up to 100: "30% advance; 70% open account
60 days from BL date", "100% LC at sight", "50% D/P, 50% D/A 90 days from BL date". Pure.
"""

from __future__ import annotations

from dataclasses import dataclass
from decimal import Decimal

from app.core.access_constants import PaymentTermKind, PaymentTermTrigger

HUNDRED = Decimal(100)

_NAMES: dict[PaymentTermKind, str] = {
    PaymentTermKind.ADVANCE: "advance",
    PaymentTermKind.LC_SIGHT: "LC at sight",
    PaymentTermKind.LC_USANCE: "LC usance",
    PaymentTermKind.DP: "D/P",
    PaymentTermKind.DA: "D/A",
    PaymentTermKind.OPEN_ACCOUNT: "open account",
    PaymentTermKind.MILESTONE: "",
}
_TRIGGERS: dict[PaymentTermTrigger, str] = {
    PaymentTermTrigger.ORDER: "order",
    PaymentTermTrigger.BL_DATE: "BL date",
    PaymentTermTrigger.INVOICE_DATE: "invoice date",
    PaymentTermTrigger.SIGHT: "sight",
    PaymentTermTrigger.ARRIVAL: "arrival",
    PaymentTermTrigger.DELIVERY: "delivery",
}
# Kinds whose component needs a number of days (a credit period) and the default trigger.
_NEEDS_DAYS: dict[PaymentTermKind, PaymentTermTrigger] = {
    PaymentTermKind.LC_USANCE: PaymentTermTrigger.BL_DATE,
    PaymentTermKind.DA: PaymentTermTrigger.BL_DATE,
    PaymentTermKind.OPEN_ACCOUNT: PaymentTermTrigger.INVOICE_DATE,
}
_NO_DAYS = frozenset({PaymentTermKind.LC_SIGHT, PaymentTermKind.DP})


@dataclass(frozen=True, slots=True)
class TermComponent:
    kind: PaymentTermKind
    percent: Decimal
    days: int | None = None
    trigger: PaymentTermTrigger | None = None
    label: str | None = None  # milestone wording ("on approval of pre-shipment samples")


def component_problem(c: TermComponent) -> str | None:
    """Why a component is not usable, or None."""
    if not Decimal(0) < c.percent <= HUNDRED:
        return "percent"
    if c.kind in _NEEDS_DAYS and not c.days:
        return "days_required"
    if c.kind in _NO_DAYS and c.days:
        return "days_not_allowed"
    if c.kind is PaymentTermKind.MILESTONE and not (c.label and c.label.strip()):
        return "label_required"
    return None


def components_problem(components: list[TermComponent]) -> str | None:
    if not components:
        return "empty"
    for c in components:
        problem = component_problem(c)
        if problem is not None:
            return problem
    if sum((c.percent for c in components), Decimal(0)) != HUNDRED:
        return "total"
    return None


def _pct(value: Decimal) -> str:
    text = format(value.normalize(), "f")
    return f"{text}%"


def describe_component(c: TermComponent) -> str:
    if c.kind is PaymentTermKind.MILESTONE:
        return f"{_pct(c.percent)} {(c.label or '').strip()}"
    parts = [_pct(c.percent), _NAMES[c.kind]]
    if c.days:
        trigger = c.trigger or _NEEDS_DAYS.get(c.kind, PaymentTermTrigger.INVOICE_DATE)
        parts.append(f"{c.days} days from {_TRIGGERS[trigger]}")
    elif (
        c.kind is PaymentTermKind.ADVANCE
        and c.trigger
        and c.trigger is not PaymentTermTrigger.ORDER
    ):
        parts.append(f"before {_TRIGGERS[c.trigger]}")
    return " ".join(parts)


def describe(components: list[TermComponent]) -> str:
    """The wording printed on documents when the person didn't write their own."""
    return "; ".join(describe_component(c) for c in components)[:500]


def advance_percent(components: list[TermComponent]) -> Decimal:
    return sum((c.percent for c in components if c.kind is PaymentTermKind.ADVANCE), Decimal(0))


def credit_days(components: list[TermComponent]) -> int | None:
    """The longest credit period, for due dates (None when everything is paid up front)."""
    days = [c.days for c in components if c.days]
    return max(days) if days else None

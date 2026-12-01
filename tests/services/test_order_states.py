"""Status machines: every allowed move passes, every other move is refused."""

from __future__ import annotations

from collections.abc import Mapping
from enum import StrEnum

import pytest

from app.core.exceptions import ConflictError
from app.core.order_constants import (
    PurchaseOrderStatus,
    QuotationStatus,
    RequirementStatus,
    SalesOrderStatus,
)
from app.services.order_states import (
    PURCHASE_ORDER_TRANSITIONS,
    QUOTATION_TRANSITIONS,
    REASON_REQUIRED,
    REQUIREMENT_TRANSITIONS,
    SALES_ORDER_TRANSITIONS,
    can_transition,
    ensure_transition,
    label,
)

TABLES: list[tuple[str, type[StrEnum], Mapping[StrEnum, frozenset[StrEnum]]]] = [
    ("requirement", RequirementStatus, REQUIREMENT_TRANSITIONS),  # type: ignore[list-item]
    ("quotation", QuotationStatus, QUOTATION_TRANSITIONS),  # type: ignore[list-item]
    ("sales order", SalesOrderStatus, SALES_ORDER_TRANSITIONS),  # type: ignore[list-item]
    ("purchase order", PurchaseOrderStatus, PURCHASE_ORDER_TRANSITIONS),  # type: ignore[list-item]
]


def _pairs() -> list[tuple[str, Mapping[StrEnum, frozenset[StrEnum]], StrEnum, StrEnum]]:
    return [
        (kind, table, a, b) for kind, enum, table in TABLES for a in enum for b in enum
    ]


@pytest.mark.parametrize(("kind", "enum", "table"), TABLES)
def test_every_status_has_a_row(
    kind: str, enum: type[StrEnum], table: Mapping[StrEnum, frozenset[StrEnum]]
) -> None:
    assert set(table) == set(enum)
    for targets in table.values():
        assert targets <= set(enum)


@pytest.mark.parametrize(("kind", "table", "current", "target"), _pairs())
def test_transition_matrix(
    kind: str, table: Mapping[StrEnum, frozenset[StrEnum]], current: StrEnum, target: StrEnum
) -> None:
    allowed = target in table[current]
    assert can_transition(table, current, target) is allowed
    if allowed:
        ensure_transition(kind, table, current, target, reason="synthetic reason")
    else:
        with pytest.raises(ConflictError) as e:
            ensure_transition(kind, table, current, target, reason="synthetic reason")
        assert e.value.details == {"from": current.value, "to": target.value}
        assert kind in e.value.message


def test_no_status_moves_to_itself() -> None:
    for _, _, table in TABLES:
        for status, targets in table.items():
            assert status not in targets


@pytest.mark.parametrize(
    ("table", "current", "target"),
    [
        (REQUIREMENT_TRANSITIONS, RequirementStatus.NEW, RequirementStatus.LOST),
        (REQUIREMENT_TRANSITIONS, RequirementStatus.NEW, RequirementStatus.CANCELLED),
        (QUOTATION_TRANSITIONS, QuotationStatus.SENT, QuotationStatus.REJECTED),
        (SALES_ORDER_TRANSITIONS, SalesOrderStatus.DRAFT, SalesOrderStatus.CANCELLED),
        (PURCHASE_ORDER_TRANSITIONS, PurchaseOrderStatus.ISSUED, PurchaseOrderStatus.CANCELLED),
    ],
)
def test_closing_moves_need_a_reason(
    table: Mapping[StrEnum, frozenset[StrEnum]], current: StrEnum, target: StrEnum
) -> None:
    assert target in REASON_REQUIRED
    for reason in (None, "", "   "):
        with pytest.raises(ConflictError, match="reason"):
            ensure_transition("x", table, current, target, reason=reason)
    ensure_transition("x", table, current, target, reason="Buyer went elsewhere")


def test_terminal_states() -> None:
    assert REQUIREMENT_TRANSITIONS[RequirementStatus.WON] == frozenset()
    assert QUOTATION_TRANSITIONS[QuotationStatus.ACCEPTED] == frozenset()
    assert QUOTATION_TRANSITIONS[QuotationStatus.SUPERSEDED] == frozenset()
    assert SALES_ORDER_TRANSITIONS[SalesOrderStatus.CLOSED] == frozenset()
    assert PURCHASE_ORDER_TRANSITIONS[PurchaseOrderStatus.CANCELLED] == frozenset()


def test_labels() -> None:
    assert label("pi_issued") == "PI issued"
    assert label("in_production") == "In production"
    assert label("something_new") == "Something new"
    for _, enum, _ in TABLES:
        for status in enum:
            assert "agent" not in label(status).lower()

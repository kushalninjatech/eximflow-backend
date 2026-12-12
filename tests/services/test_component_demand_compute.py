"""Component demand arithmetic (#674, ADR 0731), hermetic: required quantity rounds up with scrap,
need-by from the lead time, the suggestion walk in need-by order, coverage rounding."""

from __future__ import annotations

import uuid
from datetime import UTC, date, datetime
from decimal import Decimal

from app.services.component_demand.compute import (
    OpenRow,
    SupplierLead,
    coverage,
    lead_time,
    need_by,
    open_quantity,
    required_quantity,
    stored_order_qty,
    stored_per_unit,
    suggest,
)

D = Decimal
T0 = datetime(2026, 12, 1, tzinfo=UTC)


def test_required_quantity_rounds_up() -> None:
    # AC1: 0.25 MTR canvas per tote, 5 % scrap, 100 totes -> 26.25 MTR; 2 rivets -> 200.
    assert required_quantity(D("0.25"), D("100"), D("5")) == D("26.2500")
    assert required_quantity(D("2"), D("100"), D("0")) == D("200.0000")
    # Anything past four decimals goes up, never down.
    assert required_quantity(D("0.000001"), D("1"), D("0")) == D("0.0001")
    assert required_quantity(D("0.333333"), D("1"), D("0")) == D("0.3334")
    assert required_quantity(D("0.1"), D("3"), D("2.5")) == D("0.3075")
    assert required_quantity(D("0.123457"), D("7"), D("3.33")) == D("0.8930")
    # Nothing ordered, nothing required.
    assert required_quantity(D("2"), D("0"), D("5")) == D("0.0000")


def test_need_by() -> None:
    ship = date(2027, 3, 15)
    assert need_by(ship, 14) == date(2027, 3, 1)
    assert need_by(ship, 0) == ship
    assert need_by(None, 14) is None
    # The preferred supplier's lead time wins, even when slower; unset there counts as 0.
    assert lead_time([SupplierLead(False, 5), SupplierLead(True, 30)]) == 30
    assert lead_time([SupplierLead(False, 5), SupplierLead(True, None)]) == 0
    # Else the quickest live supplier that says; else 0.
    assert (
        lead_time([SupplierLead(False, 21), SupplierLead(False, None), SupplierLead(False, 9)]) == 9
    )
    assert lead_time([SupplierLead(False, None)]) == 0
    assert lead_time([]) == 0


def _row(qty: str, need: date | None, minutes: int = 0) -> OpenRow:
    return OpenRow(
        id=uuid.uuid4(),
        need_by=need,
        created_at=T0.replace(minute=minutes),
        open_qty=D(qty),
    )


def test_suggestion_walk() -> None:
    # AC2: 200 needed by 1 Feb (order A), 300 by 1 Mar (order B); 150 in stock, 100 on order.
    a = _row("200", date(2027, 2, 1))
    b = _row("300", date(2027, 3, 1))
    total, rows = suggest([b, a], D("150"), D("100"))
    assert total == D("250")
    assert rows == {a.id: D("0"), b.id: D("250")}
    # Rows without a need-by date go last; ties by creation time.
    c = _row("50", None)
    d = _row("40", date(2027, 1, 1), minutes=5)
    e = _row("40", date(2027, 1, 1), minutes=1)
    total, rows = suggest([c, d, e], D("60"), D("0"))
    assert rows == {e.id: D("0"), d.id: D("20"), c.id: D("50")}
    assert total == sum(rows.values())
    # More supply than demand: nothing to buy.
    total, rows = suggest([a, b], D("1000"), D("0"))
    assert total == D("0")
    assert set(rows.values()) == {D("0")}
    # No supply: everything open is suggested.
    total, _ = suggest([a, b], D("0"), D("0"))
    assert total == D("500")


def test_open_quantity() -> None:
    assert open_quantity(D("200"), D("0")) == D("200")
    assert open_quantity(D("200"), D("200")) == D("0")
    assert open_quantity(D("200"), D("250")) == D("0")


def test_coverage_rounding() -> None:
    # AC5: 26.25 of 26.25 and 100 of 200 -> 75.0.
    assert coverage([(D("26.25"), D("26.25")), (D("200"), D("100"))]) == D("75.0")
    # Over-covered rows count as 100 %, never more.
    assert coverage([(D("10"), D("30")), (D("10"), D("0"))]) == D("50.0")
    # Half up at one decimal: 1/3 -> 33.3, 2/3 -> 66.7, 0.05 % -> 0.1.
    assert coverage([(D("3"), D("1"))]) == D("33.3")
    assert coverage([(D("3"), D("2"))]) == D("66.7")
    assert coverage([(D("2000"), D("1"))]) == D("0.1")
    assert coverage([(D("10"), D("0"))]) == D("0.0")
    assert coverage([]) is None


def test_stored_values_reproduce_required() -> None:
    # 0.5 KGM per unit of a component kept in TNE is 0.0005 TNE; a tinier one rounds up, not to 0.
    assert stored_per_unit(D("0.0005")) == D("0.000500")
    assert stored_per_unit(D("0.0000004")) == D("0.000001")
    assert stored_order_qty(D("3.33333333")) == D("3.3334")
    per_unit, qty = stored_per_unit(D("0.0000004")), stored_order_qty(D("3"))
    assert required_quantity(per_unit, qty, D("0")) == D("0.0001")

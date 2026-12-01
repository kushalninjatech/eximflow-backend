"""Service plumbing without a database: pricing glue on unsaved rows, advances, redaction, boards,
last-price choice."""

from __future__ import annotations

import uuid
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from types import SimpleNamespace
from typing import Any, cast

import pytest

from app.core.constants import ActorType
from app.core.exceptions import UnprocessableError
from app.core.order_constants import QuotationStatus
from app.core.tenancy import TenantContext
from app.models.orders import PurchaseOrder, PurchaseOrderLine, Quotation, QuotationLine, SalesOrder
from app.repositories.orders import GroupStat, PartyRef, PriceHit
from app.services.numbering_service import NumberingService
from app.services.order_support import OrderBase, OrderRepositories, end_of_day, missing_text
from app.services.requirement_service import _best_price, _price_ref

D = Decimal
CUSTOMER_A, CUSTOMER_B = uuid.uuid4(), uuid.uuid4()


class FakeLookups:
    async def parties(self, ids: list[uuid.UUID]) -> dict[uuid.UUID, PartyRef]:
        names = {CUSTOMER_A: "Zeta Synthetic", CUSTOMER_B: "alpha synthetic"}
        return {i: PartyRef(i, names[i], ("customer",), None) for i in ids if i in names}


def service(*, costs_visible: bool = True) -> OrderBase:
    ctx = TenantContext(tenant_id=uuid.uuid4(), actor_type=ActorType.HUMAN, actor_id=uuid.uuid4())
    repos = cast(OrderRepositories, SimpleNamespace(lookups=FakeLookups()))
    return OrderBase(ctx, repos, cast(NumberingService, None), costs_visible=costs_visible)


def quotation(**kw: Any) -> Quotation:
    values: dict[str, Any] = {
        "currency": "USD",
        "incoterm": "CIF",
        "freight_amount": D("100"),
        "insurance_amount": None,
        "insurance_rate_pct": D("0.5"),
        "insurance_cover_pct": D("110"),
        "discount_pct": None,
        "discount_amount": None,
    }
    values.update(kw)
    return Quotation(**values)


def qline(qty: str, price: str | None, cost: str | None = None) -> QuotationLine:
    return QuotationLine(
        quantity=D(qty),
        unit_price=None if price is None else D(price),
        discount_pct=D(0),
        unit_cost=None if cost is None else D(cost),
    )


def test_reprice_stores_totals_and_line_amounts() -> None:
    q = quotation()
    lines = [qline("10", "100", "80"), qline("3", "0.3333", "0.2")]
    service()._reprice(q, lines)
    assert q.pricing_status == "complete"
    assert q.pricing_missing == []
    assert [ln.line_total for ln in lines] == [D("1000.00"), D("1.00")]
    assert q.subtotal_amount == D("1001.00")
    assert q.insurance_total == D("6.09")  # 0.0055 * 1101 / 0.9945 = 6.089
    assert q.total_amount == D("1107.09")
    assert q.cost_total == D("800.60")
    assert q.margin_amount == D("200.40")


def test_reprice_incomplete_keeps_line_amounts_and_clears_totals() -> None:
    q = quotation(freight_amount=None, total_amount=D("1"), margin_amount=D("1"))
    lines = [qline("10", "100"), qline("1", None)]
    service()._reprice(q, lines)
    assert q.pricing_status == "incomplete"
    assert q.pricing_missing == ["price:2", "freight"]
    assert lines[0].line_total == D("1000.00")
    assert lines[1].line_total is None
    assert q.total_amount is None
    assert q.margin_amount is None


def test_reprice_rejects_inconsistent_input() -> None:
    q = quotation(incoterm="FOB")
    with pytest.raises(UnprocessableError) as e:
        service()._reprice(q, [qline("1", "1")])
    assert e.value.details == {"code": "freight_not_allowed"}


def test_reprice_purchase_order_without_incoterm() -> None:
    po = PurchaseOrder(
        currency="INR",
        incoterm=None,
        freight_amount=D("500"),
        insurance_amount=None,
        insurance_rate_pct=None,
        insurance_cover_pct=D(110),
        discount_pct=None,
        discount_amount=None,
    )
    ln = PurchaseOrderLine(quantity=D("100"), unit_price=D("82.5"), discount_pct=D(0))
    service()._reprice(po, [ln])
    assert po.total_amount == D("8750.00")
    assert po.cost_total is None


@pytest.mark.parametrize(
    ("pct", "amount", "total", "expected", "error"),
    [
        (D("30"), None, D("1000.01"), D("300.00"), None),
        (None, D("250"), D("1000"), D("250"), None),
        (None, D("250.001"), D("1000"), None, "too_precise"),
        (None, D("1000.01"), D("1000"), None, "advance_too_large"),
        (D("50"), None, None, None, None),
        (None, None, D("10"), None, None),
    ],
)
def test_apply_advance(
    pct: Decimal | None,
    amount: Decimal | None,
    total: Decimal | None,
    expected: Decimal | None,
    error: str | None,
) -> None:
    so = SalesOrder(currency="USD", total_amount=total)
    if error:
        with pytest.raises(UnprocessableError) as e:
            service()._apply_advance(so, pct=pct, amount=amount)
        assert e.value.details == {"code": error}
        return
    service()._apply_advance(so, pct=pct, amount=amount)
    assert so.advance_amount == expected
    assert so.advance_pct == pct


def test_missing_text_and_end_of_day() -> None:
    assert missing_text(["price:2", "freight", "insurance"]) == (
        "the price on line 2, freight, insurance"
    )
    assert end_of_day(date(2026, 12, 31)) == datetime(2027, 1, 1, tzinfo=UTC)


def _hit(product: uuid.UUID, price: str, incoterm: str, days_ago: int) -> PriceHit:
    at = datetime(2026, 12, 1, tzinfo=UTC) - timedelta(days=days_ago)
    return PriceHit(product, D(price), incoterm, "QT-26-001", 2, at, "quotation")


def test_best_price_prefers_same_incoterm_then_most_recent() -> None:
    p1, p2 = uuid.uuid4(), uuid.uuid4()
    hits = [
        _hit(p1, "1.00", "FOB", 30),
        _hit(p1, "1.10", "FOB", 10),
        _hit(p1, "1.50", "CIF", 1),
        _hit(p2, "2.00", "CIF", 5),
    ]
    best = _best_price(hits, "FOB")
    assert best[p1].unit_price == D("1.10")
    assert best[p2].unit_price == D("2.00")  # other terms are better than nothing
    assert _best_price(hits, "CIF")[p1].unit_price == D("1.50")
    assert _price_ref(best[p1]) == "QT-26-001 r2 · FOB · 2026-11-21"


async def test_board_groups_counts_sums_and_cursor() -> None:
    svc = service()
    now = datetime(2026, 12, 1, tzinfo=UTC)
    rows = [
        SimpleNamespace(id=uuid.uuid4(), status="draft", customer_id=CUSTOMER_A, created_at=now)
        for _ in range(3)
    ]
    stats = [
        GroupStat("draft", "USD", 2, D("10.5")),
        GroupStat("draft", "EUR", 1, D("1")),
        GroupStat("sent", "USD", 1, None),
    ]
    heads = [(rows[0], 1), (rows[1], 2), (rows[2], 3)]

    async def to_reads(objs: list[Any]) -> list[str]:
        return [str(o.id) for o in objs]

    board = await svc._board(
        stats=stats,
        heads=heads,
        group_by="stage",
        statuses=list(QuotationStatus),
        show_empty=False,
        per_group=2,
        empty_label="No customer",
        totals_visible=True,
        to_reads=to_reads,
    )
    assert [g.key for g in board.groups] == ["draft", "sent"]
    draft = board.groups[0]
    assert draft.count == 3
    assert [(t.currency, t.amount) for t in draft.totals] == [("EUR", D("1")), ("USD", D("10.5"))]
    assert draft.items == [str(rows[0].id), str(rows[1].id)]
    assert draft.next_cursor is not None
    assert board.groups[1].totals == []
    assert board.groups[1].count == 1


async def test_board_by_customer_sorts_by_name_and_hides_totals() -> None:
    svc = service()
    stats = [
        GroupStat(CUSTOMER_A, "USD", 1, D("5")),
        GroupStat(CUSTOMER_B, "USD", 2, D("7")),
        GroupStat(None, None, 1, None),
    ]

    async def to_reads(objs: list[Any]) -> list[str]:
        return []

    board = await svc._board(
        stats=stats,
        heads=[],
        group_by="customer",
        statuses=[],
        show_empty=True,
        per_group=5,
        empty_label="No customer",
        totals_visible=False,
        to_reads=to_reads,
    )
    assert [g.label for g in board.groups] == ["alpha synthetic", "Zeta Synthetic", "No customer"]
    assert [g.key for g in board.groups][-1] == "none"
    assert all(g.totals == [] for g in board.groups)


def test_redaction_switch() -> None:
    q = quotation(
        id=uuid.uuid4(),
        ref="QT-26-001",
        revision=1,
        status="draft",
        trade_direction="export",
        incoterm_place=None,
        payment_terms=None,
        notes=None,
        pricing_status="complete",
        pricing_missing=[],
        subtotal_amount=D("1"),
        discount_total=D("0"),
        goods_amount=D("1"),
        insurance_total=D("0"),
        total_amount=D("1"),
        cost_total=D("0.5"),
        margin_amount=D("0.5"),
        margin_pct=D("50"),
        version=1,
        created_at=datetime(2026, 12, 1, tzinfo=UTC),
        updated_at=datetime(2026, 12, 1, tzinfo=UTC),
        requirement_id=None,
        customer_id=CUSTOMER_A,
        valid_until=None,
        supersedes_id=None,
        sent_at=None,
        decided_at=None,
        decision_reason=None,
    )
    hidden = service(costs_visible=False).quotation_read(q, {})
    shown = service(costs_visible=True).quotation_read(q, {CUSTOMER_A: "Zeta"})
    assert (hidden.costs_visible, hidden.margin_amount, hidden.cost_total) == (False, None, None)
    assert hidden.total_amount == D("1")
    assert (shown.costs_visible, shown.margin_pct, shown.customer_name) == (True, D("50"), "Zeta")

"""Margin of a shipment and of a sales order (ADR 0371 "Profit"): the percentage rounding, null
propagation, the FX sign, the split of a receipt's bank charges, and the whole read over fake
repositories (costs, revenue with notes, charges, FX, incentives, provisional reasons, hiding, the
order roll-up). Hermetic."""

from __future__ import annotations

import uuid
from dataclasses import dataclass, field
from datetime import UTC, date, datetime
from decimal import Decimal
from types import SimpleNamespace
from typing import Any

import pytest

from app.core import clock, copy
from app.core.access_policy import AccessPolicy
from app.core.constants import Role
from app.core.exceptions import NotFoundError
from app.core.money_constants import RealisedFxStatus
from app.repositories.margin import (
    ClaimFacts,
    InvoiceFacts,
    MarginRepository,
    OrderFacts,
    ReceiptShare,
    ShipmentFacts,
    ShippedPrice,
)
from app.repositories.shipment_costs import (
    BilledService,
    OrderLineFacts,
    RateRow,
    SheetFacts,
    ShipmentCostsRepository,
    ShippedQty,
)
from app.schemas.margin import MarginRead
from app.schemas.shipment_costs import (
    ShipmentCostItemRead,
    ShipmentCostsRead,
    ShipmentCostTotals,
)
from app.schemas.shipment_execution import MoneyAmount
from app.services.margin_service import (
    LINE_KEYS,
    LINE_OF_CATEGORY,
    MarginService,
    margin_of,
    margin_pct,
    receipt_charges,
)
from app.services.payments.realised_fx import FxResult

D = Decimal
TENANT = uuid.uuid4()
NOW = datetime(2026, 12, 10, 9, 0, tzinfo=UTC)
TODAY = NOW.date()
SHIPMENT = uuid.UUID(int=1)
SHIPMENT2 = uuid.UUID(int=2)
ORDER = uuid.UUID(int=10)


@pytest.fixture(autouse=True)
def frozen() -> Any:
    with clock.frozen_at(NOW):
        yield


# ---------------------------------------------------------------- pure rules


@pytest.mark.parametrize(
    ("margin", "revenue", "expected"),
    [
        (D("6460"), D("46000"), D("14.04")),  # 14.0434... down
        (D("5755"), D("45540"), D("12.64")),  # 12.6372... up
        (D("1"), D("8"), D("12.50")),
        (D("1"), D("3"), D("33.33")),
        (D("2"), D("3"), D("66.67")),
        (D("0.005"), D("1"), D("0.50")),
        (D("0.0005"), D("1"), D("0.05")),  # 0.05 exactly: half up keeps it
        (D("-500"), D("2000"), D("-25.00")),
        (D("5"), D("0"), None),
        (None, D("100"), None),
        (D("5"), None, None),
    ],
)
def test_percentage_is_two_decimals_half_up_and_null_without_revenue(
    margin: Decimal | None, revenue: Decimal | None, expected: Decimal | None
) -> None:
    assert margin_pct(margin, revenue) == expected


def test_half_up_at_the_third_decimal() -> None:
    assert margin_pct(D("1.005"), D("100")) == D("1.01")
    assert margin_pct(D("1.004"), D("100")) == D("1.00")


def test_margin_is_income_less_costs_and_null_without_revenue() -> None:
    side = {
        "revenue": D("45540"),
        "product_cost": D("38160"),
        "freight": D("1700"),
        "bank_charges": D("45"),
        "fx": D("120"),
    }
    assert margin_of(side) == D("5755")  # type: ignore[arg-type]
    assert margin_of({**side, "incentives": D("460")}) == D("6215")  # type: ignore[arg-type]
    assert margin_of({"fx": D("5")}) is None
    assert margin_of({}) is None


def test_a_fx_loss_reduces_the_margin() -> None:
    assert margin_of({"revenue": D("1000"), "fx": D("-30")}) == D("970")


def test_every_cost_category_maps_to_a_margin_line() -> None:
    from app.services.shipment_costs_service import CATEGORIES

    assert set(LINE_OF_CATEGORY) == set(CATEGORIES)
    assert LINE_OF_CATEGORY["transport"] == "inland"
    assert LINE_OF_CATEGORY["port"] == "other"
    assert set(LINE_OF_CATEGORY.values()) <= set(LINE_KEYS)
    assert set(copy.MARGIN_LINE_LABELS) == set(LINE_KEYS)


def _share(
    payment: uuid.UUID, alloc: int, invoice: uuid.UUID, amount: str, charges: str = "10"
) -> ReceiptShare:
    return ReceiptShare(
        payment,
        uuid.UUID(int=100 + alloc),
        invoice,
        D(amount),
        "USD",
        date(2026, 12, 1),
        D(charges),
    )


def test_a_receipts_charges_split_by_allocated_amount_and_add_up_exactly() -> None:
    pay = uuid.uuid4()
    inv_a, inv_b = uuid.uuid4(), uuid.uuid4()
    shares = [_share(pay, 1, inv_a, "100"), _share(pay, 2, inv_b, "200")]
    a = receipt_charges(shares, {inv_a})
    b = receipt_charges(shares, {inv_b})
    key = (pay, "USD", date(2026, 12, 1))
    assert a[key] == D("3.33")
    assert b[key] == D("6.67")
    assert a[key] + b[key] == D("10.00")


def test_an_odd_cent_goes_to_the_largest_remainder() -> None:
    pay = uuid.uuid4()
    invoices = [uuid.uuid4() for _ in range(3)]
    shares = [_share(pay, i + 1, inv, "100", "0.01") for i, inv in enumerate(invoices)]
    parts = [
        receipt_charges(shares, {inv}).get((pay, "USD", date(2026, 12, 1)), D(0))
        for inv in invoices
    ]
    assert sum(parts) == D("0.01")
    assert sorted(parts) == [D(0), D(0), D("0.01")]


def test_charges_on_other_invoices_only_are_not_ours() -> None:
    pay = uuid.uuid4()
    other = uuid.uuid4()
    assert receipt_charges([_share(pay, 1, other, "100")], {uuid.uuid4()}) == {}


# ---------------------------------------------------------------- fakes


def cost_item(
    category: str,
    *,
    costed: str | None = None,
    actual: str | None = None,
    currency: str = "USD",
    fx_rate: str | None = "1",
) -> ShipmentCostItemRead:
    return ShipmentCostItemRead(
        id=category,
        category=category,  # type: ignore[arg-type]
        category_label=category,
        description=category,
        costed=None if costed is None else MoneyAmount(currency=currency, amount=D(costed)),
        actual=None if actual is None else MoneyAmount(currency=currency, amount=D(actual)),
        fx_rate=fx_rate,
        party_name=None,
        source_ref=None,
        vendor_bill_id=None,
    )


class FakeCosts:
    """Stands in for the shipment-costs service: a fixed read per shipment."""

    def __init__(self, reads: dict[uuid.UUID, ShipmentCostsRead]) -> None:
        self.reads = reads

    async def get(self, shipment_id: uuid.UUID) -> ShipmentCostsRead:
        return self.reads[shipment_id]


def costs_read(
    shipment: uuid.UUID,
    *items: ShipmentCostItemRead,
    visible: bool = True,
    unconverted: bool = False,
) -> ShipmentCostsRead:
    return ShipmentCostsRead(
        shipment_id=shipment,
        visible=visible,
        base_currency="USD",
        value_fx_rate=None,
        unconverted=unconverted,
        items=list(items),
        totals=ShipmentCostTotals(costed_base=None, actual_base=None),
    )


def invoice(
    total: str = "1000",
    *,
    credited: str = "0",
    debited: str = "0",
    outstanding: str = "0",
    currency: str = "USD",
    booked_rate: str | None = None,
    issue_date: date = date(2026, 12, 1),
) -> InvoiceFacts:
    return InvoiceFacts(
        id=uuid.uuid4(),
        currency=currency,
        issue_date=issue_date,
        total=D(total),
        credited=D(credited),
        debited=D(debited),
        outstanding=D(outstanding),
        booked_rate=None if booked_rate is None else D(booked_rate),
        booked_base="USD" if booked_rate is not None else None,
    )


@dataclass
class FakeRepo(MarginRepository):
    shipments: dict[uuid.UUID, ShipmentFacts] = field(default_factory=dict)
    order_facts: OrderFacts | None = field(default_factory=lambda: OrderFacts(ORDER, "USD"))
    live: list[uuid.UUID] = field(default_factory=list)
    prices: dict[uuid.UUID, list[ShippedPrice]] = field(default_factory=dict)
    shipment_invoices: dict[uuid.UUID, list[InvoiceFacts]] = field(default_factory=dict)
    unshipped_invoices: list[InvoiceFacts] = field(default_factory=list)
    shares: list[ReceiptShare] = field(default_factory=list)
    claim_facts: dict[uuid.UUID, list[ClaimFacts]] = field(default_factory=dict)

    def __post_init__(self) -> None:
        self.db = None  # type: ignore[assignment]

    async def shipment(self, shipment_id: uuid.UUID) -> ShipmentFacts | None:
        return self.shipments.get(shipment_id)

    async def order(self, order_id: uuid.UUID) -> OrderFacts | None:
        return self.order_facts

    async def live_shipment_facts(self, order_id: uuid.UUID) -> list[ShipmentFacts]:
        return [self.shipments[i] for i in self.live]

    async def has_live_shipments(self, order_id: uuid.UUID) -> bool:
        return bool(self.live)

    async def shipped_prices(self, shipment_id: uuid.UUID) -> list[ShippedPrice]:
        return self.prices.get(shipment_id, [])

    async def invoices(
        self, *, shipment_id: uuid.UUID | None = None, unshipped_of_order: uuid.UUID | None = None
    ) -> list[InvoiceFacts]:
        if shipment_id is not None:
            return self.shipment_invoices.get(shipment_id, [])
        return self.unshipped_invoices

    async def receipt_shares(self, invoice_ids: list[uuid.UUID]) -> list[ReceiptShare]:
        ours = {s.payment_id for s in self.shares if s.invoice_id in set(invoice_ids)}
        return [s for s in self.shares if s.payment_id in ours]

    async def claims(self, shipment_id: uuid.UUID) -> list[ClaimFacts]:
        return self.claim_facts.get(shipment_id, [])


@dataclass
class FakeCostsRepo(ShipmentCostsRepository):
    rate_rows: list[RateRow] = field(default_factory=list)
    sheet: SheetFacts | None = None
    lines: list[OrderLineFacts] = field(default_factory=list)
    shipped_rows: list[ShippedQty] = field(default_factory=list)
    order_bills: list[BilledService] = field(default_factory=list)

    def __post_init__(self) -> None:
        self.db = None  # type: ignore[assignment]

    async def base_currency(self, tenant_id: uuid.UUID) -> str | None:
        return "USD"

    async def rates(self, currencies: Any, *, start: date, end: date) -> list[RateRow]:
        return self.rate_rows

    async def cost_sheet(self, sales_order_id: uuid.UUID) -> SheetFacts | None:
        return self.sheet

    async def order_lines(self, sales_order_id: uuid.UUID) -> list[OrderLineFacts]:
        return self.lines

    async def shipped(self, sales_order_id: uuid.UUID) -> list[ShippedQty]:
        return self.shipped_rows

    async def billed_services(
        self, shipment_id: uuid.UUID, sales_order_id: uuid.UUID | None
    ) -> list[BilledService]:
        return self.order_bills

    async def billed_goods(self, order_line_ids: Any) -> list[Any]:
        return []


class FakeFx:
    """The realised-FX calculator and its repository: fixed gains (None = no rate)."""

    def __init__(self, gains: list[Decimal | None] | None = None) -> None:
        self.gains = gains or []
        self.db = None

    async def rows(self, filters: Any, *, limit: int) -> list[Any]:
        return []

    async def compute(self, rows: Any, base: str) -> Any:
        return SimpleNamespace(
            results=[
                FxResult(
                    None,
                    None,
                    g,
                    RealisedFxStatus.COMPUTED
                    if g is not None
                    else RealisedFxStatus.REALISED_RATE_MISSING,
                )
                for g in self.gains
            ]
        )


def build(
    repo: FakeRepo,
    costs: dict[uuid.UUID, ShipmentCostsRead],
    *,
    costs_repo: FakeCostsRepo | None = None,
    fx: FakeFx | None = None,
    role: Role = Role.OWNER,
    policy: AccessPolicy | None = None,
) -> MarginService:
    fx = fx or FakeFx()
    return MarginService(
        TENANT,
        repo,
        FakeCosts(costs),  # type: ignore[arg-type]
        costs_repo or FakeCostsRepo(),  # type: ignore[arg-type]
        fx,  # type: ignore[arg-type]
        fx,  # type: ignore[arg-type]
        policy if policy is not None else AccessPolicy.for_role(role),
    )


def facts(
    shipment: uuid.UUID = SHIPMENT, *, money: str = "realised", status: str = "closed"
) -> ShipmentFacts:
    return ShipmentFacts(shipment, ORDER, status, money, "export", False)


def line(read: MarginRead, key: str) -> Any:
    return next(x for x in read.lines if x.key == key)


# ---------------------------------------------------------------- the read


async def test_the_ticket_example_composes_costed_and_actual() -> None:
    sheet = SheetFacts(
        "USD",
        {"ladder": [{"selected": True, "incentives_total": "460.0000", "components": []}]},
        "QT-1",
    )
    repo = FakeRepo(
        shipments={SHIPMENT: facts(money="invoiced", status="open")},
        prices={SHIPMENT: [ShippedPrice(uuid.UUID(int=50), D("10"), D("10"), D("46000"))]},
        shipment_invoices={SHIPMENT: [invoice("45540")]},
        claim_facts={SHIPMENT: [ClaimFacts("claimed", "USD", None)]},
    )
    repo.shipments[SHIPMENT] = ShipmentFacts(SHIPMENT, ORDER, "closed", "realised", "export", False)
    line_id = uuid.UUID(int=50)
    costs_repo = FakeCostsRepo(
        sheet=sheet,
        lines=[OrderLineFacts(line_id, D("10"), D("46000"))],
        shipped_rows=[ShippedQty(SHIPMENT, line_id, D("10"))],
    )
    costs = {
        SHIPMENT: costs_read(
            SHIPMENT,
            cost_item("product_cost", costed="38400", actual="38160"),
            cost_item("freight", costed="1600", actual="1700"),
            cost_item("bank_charges", actual="45"),
        )
    }
    read = await build(repo, costs, costs_repo=costs_repo, fx=FakeFx([D("120")])).shipment(SHIPMENT)
    assert read.amounts_visible
    assert read.currency == "USD"
    assert (line(read, "revenue").costed, line(read, "revenue").actual) == (D("46000"), D("45540"))
    assert line(read, "freight").costed == D("1600")
    assert line(read, "freight").actual == D("1700")
    assert line(read, "bank_charges").costed is None
    assert line(read, "bank_charges").actual == D("45")
    assert (line(read, "fx").kind, line(read, "fx").costed, line(read, "fx").actual) == (
        "income",
        None,
        D("120"),
    )
    assert line(read, "incentives").costed == D("460")
    assert line(read, "incentives").actual is None
    assert read.costed_margin == D("6460")  # 46000 + 460 - 38400 - 1600
    assert read.actual_margin == D("5755")  # 45540 + 120 - 38160 - 1700 - 45
    assert read.costed_margin_pct == D("14.04")
    assert read.actual_margin_pct == D("12.64")
    assert read.provisional
    assert read.provisional_reasons == ["incentive_not_credited"]
    assert read.unconverted is False


async def test_revenue_is_invoices_less_credit_notes_plus_debit_notes() -> None:
    repo = FakeRepo(
        shipments={SHIPMENT: facts()},
        shipment_invoices={
            SHIPMENT: [invoice("1000", credited="100", debited="30"), invoice("500")]
        },
    )
    read = await build(repo, {SHIPMENT: costs_read(SHIPMENT)}).shipment(SHIPMENT)
    assert line(read, "revenue").actual == D("1430")
    assert read.actual_margin == D("1430")
    assert read.provisional is False


async def test_an_invoice_counts_at_the_rate_it_was_booked_at() -> None:
    repo = FakeRepo(
        shipments={SHIPMENT: facts()},
        shipment_invoices={SHIPMENT: [invoice("1000", currency="EUR", booked_rate="1.1")]},
    )
    read = await build(repo, {SHIPMENT: costs_read(SHIPMENT)}).shipment(SHIPMENT)
    assert line(read, "revenue").actual == D("1100")


async def test_an_invoice_without_a_rate_is_flagged_and_left_out() -> None:
    repo = FakeRepo(
        shipments={SHIPMENT: facts()},
        shipment_invoices={SHIPMENT: [invoice("1000", currency="EUR"), invoice("200")]},
    )
    read = await build(repo, {SHIPMENT: costs_read(SHIPMENT)}).shipment(SHIPMENT)
    assert read.unconverted is True
    assert line(read, "revenue").actual == D("200")


async def test_a_recorded_rate_converts_the_invoice_when_not_booked() -> None:
    rates = [RateRow("EUR", "USD", date(2026, 11, 28), D("1.2"), uuid.uuid4())]
    repo = FakeRepo(
        shipments={SHIPMENT: facts()},
        shipment_invoices={SHIPMENT: [invoice("1000", currency="EUR")]},
    )
    read = await build(
        repo, {SHIPMENT: costs_read(SHIPMENT)}, costs_repo=FakeCostsRepo(rate_rows=rates)
    ).shipment(SHIPMENT)
    assert line(read, "revenue").actual == D("1200")
    assert read.unconverted is False


async def test_without_revenue_the_margin_and_percentage_are_null() -> None:
    repo = FakeRepo(shipments={SHIPMENT: facts()})
    read = await build(
        repo, {SHIPMENT: costs_read(SHIPMENT, cost_item("freight", actual="1700"))}
    ).shipment(SHIPMENT)
    assert line(read, "revenue").actual is None
    assert (read.actual_margin, read.actual_margin_pct) == (None, None)
    assert (read.costed_margin, read.costed_margin_pct) == (None, None)


async def test_the_fx_sign_picks_the_kind_and_the_amount_stays_positive() -> None:
    for gain, kind, shown, margin in [
        (D("120"), "income", D("120"), D("1120")),
        (D("-80"), "cost", D("80"), D("920")),
        (D("0"), "income", D("0"), D("1000")),
    ]:
        repo = FakeRepo(
            shipments={SHIPMENT: facts()}, shipment_invoices={SHIPMENT: [invoice("1000")]}
        )
        read = await build(repo, {SHIPMENT: costs_read(SHIPMENT)}, fx=FakeFx([gain])).shipment(
            SHIPMENT
        )
        assert (line(read, "fx").kind, line(read, "fx").actual) == (kind, shown)
        assert read.actual_margin == margin
    # Gains and losses of several allocations net; a missing rate flags it.
    repo = FakeRepo(shipments={SHIPMENT: facts()}, shipment_invoices={SHIPMENT: [invoice("1000")]})
    read = await build(
        repo, {SHIPMENT: costs_read(SHIPMENT)}, fx=FakeFx([D("50"), D("-20"), None])
    ).shipment(SHIPMENT)
    assert line(read, "fx").actual == D("30")
    assert read.unconverted is True


async def test_no_allocations_means_no_fx_line() -> None:
    repo = FakeRepo(shipments={SHIPMENT: facts()}, shipment_invoices={SHIPMENT: [invoice("1000")]})
    read = await build(repo, {SHIPMENT: costs_read(SHIPMENT)}).shipment(SHIPMENT)
    assert line(read, "fx").actual is None
    assert line(read, "fx").kind == "income"


async def test_bank_charges_of_receipts_add_to_the_billed_ones() -> None:
    mine, theirs = invoice("1000"), invoice("2000")
    pay = uuid.uuid4()
    shares = [
        ReceiptShare(pay, uuid.UUID(int=201), mine.id, D("100"), "USD", date(2026, 12, 2), D("10")),
        ReceiptShare(
            pay, uuid.UUID(int=202), theirs.id, D("200"), "USD", date(2026, 12, 2), D("10")
        ),
    ]
    repo = FakeRepo(
        shipments={SHIPMENT: facts(), SHIPMENT2: facts(SHIPMENT2)},
        shipment_invoices={SHIPMENT: [mine], SHIPMENT2: [theirs]},
        shares=shares,
    )
    reads = {
        SHIPMENT: costs_read(SHIPMENT, cost_item("bank_charges", actual="5")),
        SHIPMENT2: costs_read(SHIPMENT2),
    }
    service = build(repo, reads)
    first = await service.shipment(SHIPMENT)
    second = await service.shipment(SHIPMENT2)
    assert line(first, "bank_charges").actual == D("8.33")  # 5 billed + 3.33 of the receipt
    assert line(second, "bank_charges").actual == D("6.67")
    assert D("3.33") + D("6.67") == D("10.00")


async def test_provisional_reasons() -> None:
    cases: list[tuple[FakeRepo, ShipmentCostsRead, set[str]]] = [
        (
            FakeRepo(shipments={SHIPMENT: facts(money="partly_paid", status="open")}),
            costs_read(SHIPMENT),
            {"money_track_open"},
        ),
        (
            FakeRepo(
                shipments={SHIPMENT: facts()},
                shipment_invoices={SHIPMENT: [invoice("1000", outstanding="400")]},
            ),
            costs_read(SHIPMENT),
            {"invoice_unpaid"},
        ),
        (
            FakeRepo(
                shipments={SHIPMENT: facts()},
                claim_facts={SHIPMENT: [ClaimFacts("sanctioned", "USD", None)]},
            ),
            costs_read(SHIPMENT),
            {"incentive_not_credited"},
        ),
        (
            FakeRepo(shipments={SHIPMENT: facts()}),
            costs_read(SHIPMENT, cost_item("freight", costed="1600")),
            {"actual_missing"},
        ),
        (
            FakeRepo(
                shipments={SHIPMENT: facts()},
                shipment_invoices={SHIPMENT: [invoice("1000")]},
                claim_facts={SHIPMENT: [ClaimFacts("received", "USD", D("50"))]},
            ),
            costs_read(SHIPMENT, cost_item("freight", costed="1600", actual="1700")),
            set(),
        ),
    ]
    for repo, read, expected in cases:
        got = await build(repo, {SHIPMENT: read}).shipment(SHIPMENT)
        assert set(got.provisional_reasons) == expected, expected
        assert got.provisional is bool(expected)


async def test_a_credited_incentive_is_actual_income() -> None:
    repo = FakeRepo(
        shipments={SHIPMENT: facts()},
        shipment_invoices={SHIPMENT: [invoice("1000")]},
        claim_facts={
            SHIPMENT: [
                ClaimFacts("received", "USD", D("40")),
                ClaimFacts("claimed", "USD", D("99")),
            ]
        },
    )
    read = await build(repo, {SHIPMENT: costs_read(SHIPMENT)}).shipment(SHIPMENT)
    assert line(read, "incentives").actual == D("40")
    assert read.actual_margin == D("1040")
    assert read.provisional_reasons == ["incentive_not_credited"]


async def test_costs_are_mapped_to_lines_and_converted_with_their_own_rate() -> None:
    repo = FakeRepo(shipments={SHIPMENT: facts()}, shipment_invoices={SHIPMENT: [invoice("5000")]})
    items = [
        cost_item("transport", actual="100"),
        cost_item("port", actual="40"),
        cost_item("other", actual="10"),
        cost_item("insurance", actual="200", currency="EUR", fx_rate="1.25"),
        cost_item("inspection", actual="5", currency="EUR", fx_rate=None),
    ]
    read = await build(repo, {SHIPMENT: costs_read(SHIPMENT, *items)}).shipment(SHIPMENT)
    assert line(read, "inland").actual == D("100")
    assert line(read, "other").actual == D("50")
    assert line(read, "insurance").actual == D("250")
    assert line(read, "inspection").actual is None
    assert read.unconverted is True


async def test_without_margin_visibility_the_money_is_null() -> None:
    repo = FakeRepo(shipments={SHIPMENT: facts()}, shipment_invoices={SHIPMENT: [invoice("1000")]})
    read = await build(repo, {SHIPMENT: costs_read(SHIPMENT)}, role=Role.VIEWER).shipment(SHIPMENT)
    assert read.amounts_visible is False
    assert all(x.costed is None and x.actual is None for x in read.lines)
    assert [x.key for x in read.lines] == list(LINE_KEYS)
    assert (read.costed_margin, read.actual_margin) == (None, None)
    assert read.provisional is False
    assert read.provisional_reasons == []


async def test_without_cost_visibility_the_margin_is_hidden_too() -> None:
    repo = FakeRepo(shipments={SHIPMENT: facts()}, shipment_invoices={SHIPMENT: [invoice("1000")]})
    read = await build(repo, {SHIPMENT: costs_read(SHIPMENT, visible=False)}).shipment(SHIPMENT)
    assert read.amounts_visible is False
    assert read.actual_margin is None


async def test_unknown_shipment_and_order_are_not_found() -> None:
    service = build(FakeRepo(order_facts=None), {})
    with pytest.raises(NotFoundError):
        await service.shipment(SHIPMENT)
    with pytest.raises(NotFoundError):
        await service.sales_order(ORDER)


# ---------------------------------------------------------------- the order


async def test_order_margin_is_the_sum_of_its_shipments_plus_what_no_shipment_carries() -> None:
    repo = FakeRepo(
        shipments={SHIPMENT: facts(), SHIPMENT2: facts(SHIPMENT2)},
        live=[SHIPMENT, SHIPMENT2],
        shipment_invoices={SHIPMENT: [invoice("600")], SHIPMENT2: [invoice("400")]},
        unshipped_invoices=[invoice("50")],
    )
    reads = {
        SHIPMENT: costs_read(SHIPMENT, cost_item("freight", costed="100", actual="120")),
        SHIPMENT2: costs_read(SHIPMENT2, cost_item("freight", costed="80", actual="70")),
    }
    service = build(repo, reads)
    one, two = await service.shipment(SHIPMENT), await service.shipment(SHIPMENT2)
    order = await service.sales_order(ORDER)
    assert order.subject_type == "sales_order"
    assert order.shipment_id is None
    assert order.actual_margin == (one.actual_margin or 0) + (two.actual_margin or 0) + D("50")
    assert line(order, "freight").actual == D("190")
    assert line(order, "freight").costed == D("180")
    assert line(order, "revenue").actual == D("1050")
    assert order.actual_margin_pct == margin_pct(order.actual_margin, D("1050"))


async def test_without_shipments_the_orders_own_bills_are_its_actual_cost() -> None:
    bill = BilledService(
        bill_id=uuid.uuid4(),
        bill_ref="VB-1",
        bill_date=date(2026, 12, 1),
        currency="USD",
        supplier="Seaways",
        line_id=uuid.uuid4(),
        line_no=1,
        description="Freight",
        cost_category="freight",
        amount=D("300"),
        to_order=True,
    )
    repo = FakeRepo(live=[], unshipped_invoices=[invoice("1000", outstanding="1000")])
    read = await build(repo, {}, costs_repo=FakeCostsRepo(order_bills=[bill])).sales_order(ORDER)
    assert line(read, "freight").actual == D("300")
    assert read.actual_margin == D("700")
    assert "invoice_unpaid" in read.provisional_reasons


async def test_order_margin_is_hidden_without_margin_visibility() -> None:
    repo = FakeRepo(live=[SHIPMENT], shipments={SHIPMENT: facts()})
    read = await build(repo, {SHIPMENT: costs_read(SHIPMENT)}, role=Role.VIEWER).sales_order(ORDER)
    assert read.amounts_visible is False
    assert read.actual_margin is None


async def test_an_order_without_shipments_hides_costs_from_a_caller_who_may_not_see_them() -> None:
    from app.core.access_policy import FieldClass, HiddenField, SensitiveResource
    from app.core.permissions import permissions_for

    bill = BilledService(
        bill_id=uuid.uuid4(),
        bill_ref="VB-1",
        bill_date=date(2026, 12, 1),
        currency="USD",
        supplier="Seaways",
        line_id=uuid.uuid4(),
        line_no=1,
        description="Freight",
        cost_category="freight",
        amount=D("300"),
        to_order=True,
    )
    # Margin visible, costs on supplier bills hidden.
    policy = AccessPolicy.build(
        permissions_for(Role.OWNER),
        [HiddenField(FieldClass.COST, SensitiveResource.VENDOR_BILL)],
    )
    repo = FakeRepo(live=[], unshipped_invoices=[invoice("1000")])
    service = build(repo, {}, costs_repo=FakeCostsRepo(order_bills=[bill]), policy=policy)
    read = await service.sales_order(ORDER)
    assert read.amounts_visible is False
    assert all(x.costed is None and x.actual is None for x in read.lines)
    assert (read.actual_margin, read.costed_margin) == (None, None)

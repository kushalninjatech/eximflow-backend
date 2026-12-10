"""Shipment costs (ADR 0371): the apportionment and rounding rules (USD, JPY, KWD), the component
to category table, scaling a cost sheet to a shipment, and the whole read over a fake repository:
costed against actual, apportioned order-level bills, FX within 30 days, and hiding. Hermetic."""

from __future__ import annotations

import uuid
from datetime import UTC, date, datetime
from decimal import Decimal
from typing import Any

import pytest

from app.core import clock
from app.core.access_policy import AccessPolicy
from app.core.constants import Role
from app.core.exceptions import NotFoundError
from app.core.permissions import permissions_for
from app.repositories.shipment_costs import (
    BilledGoods,
    BilledService,
    OrderLineFacts,
    RateRow,
    SheetFacts,
    ShipmentCostsRepository,
    ShipmentFacts,
    ShippedQty,
)
from app.services.shipment_costs_service import (
    CATEGORIES,
    COMPONENT_CATEGORY,
    ShipmentCostsService,
    apportion,
    bill_category,
    component_category,
    shipped_ratio,
)

D = Decimal
TENANT = uuid.uuid4()
NOW = datetime(2026, 12, 10, 9, 0, tzinfo=UTC)
TODAY = NOW.date()


def ids(n: int) -> list[uuid.UUID]:
    return sorted(uuid.UUID(int=i + 1) for i in range(n))


# ---------------------------------------------------------------- apportionment


@pytest.mark.parametrize(
    ("total", "weights", "currency", "expected"),
    [
        # Thirds of 100.00: the odd cent goes to the smaller key among equal remainders.
        ("100.00", [1, 1, 1], "USD", ["33.34", "33.33", "33.33"]),
        ("1700.00", [600, 400], "USD", ["1020.00", "680.00"]),
        ("0.01", [1, 1], "USD", ["0.01", "0.00"]),
        # Yen have no minor unit: whole yen only, the sum is exact.
        ("1000", [1, 1, 1], "JPY", ["334", "333", "333"]),
        ("100", [2, 3], "JPY", ["40", "60"]),
        # Dinars have three decimals.
        ("10.000", [1, 1, 1], "KWD", ["3.334", "3.333", "3.333"]),
    ],
)
def test_apportion_adds_up_exactly(
    total: str, weights: list[int], currency: str, expected: list[str]
) -> None:
    keys = ids(len(weights))
    parts = apportion(D(total), {k: D(w) for k, w in zip(keys, weights, strict=True)}, currency)
    assert [str(parts[k]) for k in keys] == expected
    assert sum(parts.values()) == D(total)


def test_apportion_is_proportional_to_the_remainders_not_the_key_order() -> None:
    a, b, c = ids(3)
    # 10.00 over 1:1:8 -> 1.00 / 1.00 / 8.00; 10.01 -> the extra cent goes to the largest
    # remainder (c: 8.008 -> .008 vs a: 1.001 -> .001), not to the first key.
    parts = apportion(D("10.01"), {a: D(1), b: D(1), c: D(8)}, "USD")
    assert parts == {a: D("1.00"), b: D("1.00"), c: D("8.01")}


def test_apportion_ignores_zero_weights_and_empty_splits() -> None:
    a, b = ids(2)
    assert apportion(D("5.00"), {a: D(0), b: D(2)}, "USD") == {b: D("5.00")}
    assert apportion(D("5.00"), {a: D(0)}, "USD") == {}
    assert apportion(D("5.00"), {}, "USD") == {}


# ---------------------------------------------------------------- categories


def test_every_component_code_has_a_listed_category() -> None:
    assert set(COMPONENT_CATEGORY.values()) <= set(CATEGORIES)
    assert component_category("goods") == "product_cost"
    assert component_category("packing") == "product_cost"
    assert component_category("inland_origin") == "transport"
    assert component_category("export_clearance") == "customs_broker"
    assert component_category("origin_terminal") == "port"
    assert component_category("main_freight") == "freight"
    assert component_category("destination_terminal") == "port"
    assert component_category("bank_charges") == "bank_charges"
    assert component_category("insurance") == "insurance"
    assert component_category("something_new") == "other"


def test_a_job_work_processing_charge_is_other() -> None:
    assert bill_category("freight") == "freight"
    assert bill_category("processing") == "other"


def test_cost_sheet_component_codes_are_all_mapped() -> None:
    from app.core.sales_constants import CostElementCode

    assert {c.value for c in CostElementCode} - set(COMPONENT_CATEGORY) == set()


# ---------------------------------------------------------------- scaling


def test_shipped_ratio_weights_lines_by_value() -> None:
    l1, l2 = ids(2)
    s1, s2 = ids(2)
    lines = [OrderLineFacts(l1, D(100), D(900)), OrderLineFacts(l2, D(10), D(100))]
    by_line = {l1: {s1: D(50), s2: D(50)}, l2: {s1: D(10)}}
    # s1: (0.5 * 900 + 1 * 100) / 1000 = 0.55; s2: 0.5 * 900 / 1000 = 0.45
    assert shipped_ratio(lines, by_line, s1) == D("0.55")
    assert shipped_ratio(lines, by_line, s2) == D("0.45")
    assert shipped_ratio(lines, by_line, uuid.uuid4()) is None


def test_shipped_ratio_of_unpriced_lines_averages_the_lines() -> None:
    l1, l2 = ids(2)
    s = uuid.uuid4()
    lines = [OrderLineFacts(l1, D(100), D(0)), OrderLineFacts(l2, D(10), D(0))]
    assert shipped_ratio(lines, {l1: {s: D(100)}}, s) == D("0.5")


# ---------------------------------------------------------------- the read, over a fake repo


SHIPMENT, SHIPMENT_2, ORDER, LINE = (uuid.uuid4() for _ in range(4))
S1, S2 = sorted([SHIPMENT, SHIPMENT_2])
FORWARDER = "Seaways Forwarding Synthetic"


def sheet(currency: str = "USD") -> SheetFacts:
    def c(code: str, stage: str, amount: str, percent: bool = False) -> dict[str, Any]:
        return {"code": code, "stage": stage, "label": code, "amount": amount, "percent": percent}

    return SheetFacts(
        currency=currency,
        quotation_ref="QT-26-0007",
        result={
            "ladder": [
                {"incoterm": "FOB", "selected": False, "components": [c("goods", "origin", "1")]},
                {
                    "incoterm": "CIF",
                    "selected": True,
                    "components": [
                        c("goods", "origin", "38000.0000"),
                        c("packing", "origin", "400.0000"),
                        c("export_clearance", "export", "100.0000"),
                        c("main_freight", "carriage", "1600.0000"),
                        c("insurance", "insurance", "100.0000", True),
                    ],
                },
            ]
        },
    )


class FakeRepo(ShipmentCostsRepository):
    def __init__(self) -> None:  # no session
        self.shipment_facts: ShipmentFacts | None = ShipmentFacts(SHIPMENT, ORDER, "USD")
        self.lines = [OrderLineFacts(LINE, D(1000), D(40000))]
        self.shipped_rows = [ShippedQty(SHIPMENT, LINE, D(1000))]
        self.live = [SHIPMENT]
        self.sheet_facts: SheetFacts | None = sheet()
        self.services: list[BilledService] = []
        self.goods: list[BilledGoods] = []
        self.rate_rows: list[RateRow] = []
        self.base = "USD"
        self.calls: list[str] = []

    async def base_currency(self, tenant_id: uuid.UUID) -> str | None:
        return self.base

    async def shipment(self, shipment_id: uuid.UUID) -> ShipmentFacts | None:
        if self.shipment_facts is None or shipment_id not in (SHIPMENT, S1, S2):
            return None
        return ShipmentFacts(
            shipment_id, self.shipment_facts.sales_order_id, self.shipment_facts.value_currency
        )

    async def order_lines(self, sales_order_id: uuid.UUID) -> list[OrderLineFacts]:
        self.calls.append("order_lines")
        return self.lines

    async def shipped(self, sales_order_id: uuid.UUID) -> list[ShippedQty]:
        self.calls.append("shipped")
        return self.shipped_rows

    async def live_shipments(self, sales_order_id: uuid.UUID) -> list[uuid.UUID]:
        self.calls.append("live")
        return self.live

    async def cost_sheet(self, sales_order_id: uuid.UUID) -> SheetFacts | None:
        self.calls.append("sheet")
        return self.sheet_facts

    async def billed_services(
        self, shipment_id: uuid.UUID, sales_order_id: uuid.UUID | None
    ) -> list[BilledService]:
        self.calls.append("services")
        return self.services

    async def billed_goods(self, order_line_ids: Any) -> list[BilledGoods]:
        self.calls.append("goods")
        return self.goods

    async def rates(self, currencies: Any, *, start: date, end: date) -> list[RateRow]:
        self.calls.append("rates")
        return [r for r in self.rate_rows if start <= r.rate_date <= end]


def bill(
    ref: str,
    category: str,
    amount: str,
    *,
    currency: str = "USD",
    on: date = date(2026, 11, 28),
    to_order: bool = False,
    description: str = "Ocean freight NSA-HAM",
) -> BilledService:
    return BilledService(
        bill_id=uuid.uuid4(),
        bill_ref=ref,
        bill_date=on,
        currency=currency,
        supplier=FORWARDER,
        line_id=uuid.uuid4(),
        line_no=1,
        description=description,
        cost_category=category,
        amount=D(amount),
        to_order=to_order,
    )


def service(
    repo: FakeRepo, role: Role = Role.OWNER, policy: AccessPolicy | None = None
) -> ShipmentCostsService:
    return ShipmentCostsService(
        TENANT, repo, policy if policy is not None else AccessPolicy.for_role(role)
    )


@pytest.fixture(autouse=True)
def frozen() -> Any:
    with clock.frozen_at(NOW):
        yield


async def test_ac1_costed_from_the_sheet_and_actual_from_two_bills() -> None:
    repo = FakeRepo()
    repo.services = [
        bill("VB/26-27/0012", "freight", "1700.00"),
        bill("VB/26-27/0013", "customs_broker", "90.00", description="Clearance"),
    ]
    read = await service(repo).get(SHIPMENT)
    assert read.visible is True
    assert read.base_currency == "USD"
    assert read.unconverted is False
    assert [i.category for i in read.items] == [
        "product_cost",
        "freight",
        "customs_broker",
        "insurance",
    ]
    by = {i.category: i for i in read.items}
    # Costed only: goods and insurance (nothing billed there).
    assert by["product_cost"].id == "product_cost"
    assert by["product_cost"].costed is not None
    assert by["product_cost"].actual is None
    assert by["product_cost"].costed.amount == D("38400.00")
    assert by["product_cost"].source_ref == "QT-26-0007"
    assert by["insurance"].costed is not None
    assert by["insurance"].costed.amount == D("100")
    # Billed: costed rides on the bill's row.
    freight = by["freight"]
    assert freight.costed is not None
    assert freight.costed.amount == D("1600.00")
    assert freight.actual is not None
    assert freight.actual.amount == D("1700.00")
    assert (freight.fx_rate, freight.party_name, freight.source_ref) == (
        "1",
        FORWARDER,
        "VB/26-27/0012",
    )
    assert freight.vendor_bill_id is not None
    assert freight.id != "freight"
    assert by["customs_broker"].actual is not None
    assert by["customs_broker"].actual.amount == D("90.00")
    assert read.totals.costed_base == D("40200.00")
    assert read.totals.actual_base == D("1790.00")
    assert read.value_fx_rate == "1"


async def test_the_money_serialises_as_four_decimal_strings() -> None:
    repo = FakeRepo()
    repo.services = [bill("VB/26-27/0012", "freight", "1700.00")]
    body = (await service(repo).get(SHIPMENT)).model_dump(mode="json")
    freight = next(i for i in body["items"] if i["category"] == "freight")
    assert freight["costed"] == {"amount": "1600.0000", "currency": "USD"}
    assert freight["actual"] == {"amount": "1700.0000", "currency": "USD"}
    assert body["totals"]["costed_base"] == "40200.0000"


async def test_ac2_an_order_level_bill_is_split_by_shipped_quantity_and_adds_up() -> None:
    repo = FakeRepo()
    repo.shipped_rows = [ShippedQty(S1, LINE, D(600)), ShippedQty(S2, LINE, D(400))]
    repo.live = [S1, S2]
    allocation = bill("VB/26-27/0020", "freight", "1000.01", to_order=True)
    repo.services = [allocation]
    shares = {}
    for sid in (S1, S2):
        read = await service(repo).get(sid)
        [freight] = [i for i in read.items if i.category == "freight"]
        assert freight.actual is not None
        shares[sid] = freight.actual.amount
    assert sum(shares.values()) == D("1000.01")
    assert shares[S1] == D("600.01")  # 600.006 and 400.004: the cent goes to the larger remainder
    assert shares[S2] == D("400.00")


async def test_a_direct_and_an_order_level_allocation_of_one_line_make_one_item() -> None:
    repo = FakeRepo()
    direct = bill("VB/26-27/0030", "port", "100.00")
    to_order = BilledService(**{**direct.__dict__, "amount": D("50.00"), "to_order": True})
    repo.services = [direct, to_order]
    read = await service(repo).get(SHIPMENT)
    [port] = [i for i in read.items if i.category == "port"]
    assert port.actual is not None
    assert port.actual.amount == D("150.00")
    assert port.costed is None  # the sheet has no port component


async def test_ac3_no_cost_sheet_means_costed_null_and_unbilled_means_actual_null() -> None:
    repo = FakeRepo()
    repo.sheet_facts = None
    repo.services = [bill("VB/26-27/0012", "freight", "1700.00")]
    read = await service(repo).get(SHIPMENT)
    assert [i.category for i in read.items] == ["freight"]
    assert read.items[0].costed is None
    assert read.totals.costed_base is None
    assert read.totals.actual_base == D("1700.00")
    # Costed without any bill: actual null everywhere, no actual total.
    repo.sheet_facts = sheet()
    repo.services = []
    read = await service(repo).get(SHIPMENT)
    assert read.items
    assert all(i.actual is None for i in read.items)
    assert read.totals.actual_base is None
    assert read.totals.costed_base == D("40200.00")


async def test_a_shipment_without_an_order_has_only_its_direct_bills() -> None:
    repo = FakeRepo()
    repo.shipment_facts = ShipmentFacts(SHIPMENT, None, None)
    repo.services = [bill("VB/26-27/0012", "freight", "1700.00")]
    read = await service(repo).get(SHIPMENT)
    assert [i.category for i in read.items] == ["freight"]
    assert read.items[0].costed is None
    assert read.value_fx_rate is None
    assert "order_lines" not in repo.calls


async def test_a_sheet_is_not_scaled_for_a_shipment_that_carries_nothing_of_the_order() -> None:
    repo = FakeRepo()
    repo.shipped_rows = []
    read = await service(repo).get(SHIPMENT)
    assert read.items == []
    assert read.totals.costed_base is None


async def test_the_sheet_is_scaled_to_the_shipped_share() -> None:
    repo = FakeRepo()
    repo.shipped_rows = [ShippedQty(SHIPMENT, LINE, D(250)), ShippedQty(SHIPMENT_2, LINE, D(750))]
    read = await service(repo).get(SHIPMENT)
    by = {i.category: i for i in read.items}
    assert by["product_cost"].costed is not None
    assert by["product_cost"].costed.amount == D("9600.00")  # 38400 * 250/1000
    assert by["freight"].costed is not None
    assert by["freight"].costed.amount == D("400.00")


async def test_goods_bills_are_split_by_the_order_lines_shipped_quantity() -> None:
    repo = FakeRepo()
    repo.shipped_rows = [ShippedQty(S1, LINE, D(1)), ShippedQty(S2, LINE, D(2))]
    repo.live = [S1, S2]
    repo.sheet_facts = None
    line_id = uuid.uuid4()
    repo.goods = [
        BilledGoods(
            bill_id=uuid.uuid4(),
            bill_ref="VB/26-27/0009",
            bill_date=date(2026, 11, 20),
            currency="USD",
            supplier="Ningbo Chem",
            line_id=line_id,
            line_no=1,
            po_ref="PO-26-0042",
            sales_order_line_id=LINE,
            amount=D("100.00"),
        )
    ]
    repo.shipment_facts = ShipmentFacts(S1, ORDER, None)
    read = await service(repo).get(S1)
    [goods] = read.items
    assert goods.category == "product_cost"
    assert goods.id == str(line_id)
    assert goods.description == "Goods (PO-26-0042)"
    assert goods.actual is not None
    assert goods.actual.amount == D("33.33")


async def test_ac5_a_rate_within_30_days_converts_and_an_older_one_does_not() -> None:
    repo = FakeRepo()
    repo.sheet_facts = None
    inr_fresh = bill(
        "VB/26-27/0040", "customs_broker", "8300.00", currency="INR", on=date(2026, 11, 28)
    )
    inr_stale = bill("VB/26-27/0041", "port", "8300.00", currency="INR", on=date(2026, 12, 31))
    # USD 1 = INR 83, recorded 2026-11-16 (the INR->USD rate is its inverse): 12 days before the
    # first bill, 45 days before the second.
    repo.rate_rows = [RateRow("USD", "INR", date(2026, 11, 16), D("83"), uuid.uuid4())]
    repo.services = [inr_fresh, inr_stale]
    read = await service(repo).get(SHIPMENT)
    fresh, stale = read.items
    assert fresh.fx_rate is not None  # 12 days old
    assert stale.fx_rate is None  # 45 days old
    assert read.unconverted is True
    # Only the converted bill is in the total: 8300 / 83 = 100.00 (inverse rate, one rounding).
    assert read.totals.actual_base == D("100.00")
    assert stale.actual is not None
    assert stale.actual.currency == "INR"


async def test_a_costed_row_in_another_currency_than_its_bills_is_its_own_row() -> None:
    repo = FakeRepo()
    repo.services = [bill("VB/26-27/0050", "freight", "100000.00", currency="INR")]
    repo.rate_rows = [RateRow("INR", "USD", date(2026, 11, 25), D("0.012"), uuid.uuid4())]
    read = await service(repo).get(SHIPMENT)
    freight = [i for i in read.items if i.category == "freight"]
    assert [i.id == "freight" for i in freight] == [True, False]
    assert freight[0].costed is not None
    assert freight[0].actual is None
    assert freight[1].actual is not None
    assert freight[1].costed is None
    assert freight[1].fx_rate == "0.012"
    assert read.totals.actual_base == D("1200.00")


async def test_ac6_without_cost_visibility_nothing_is_read_and_every_money_field_is_null() -> None:
    repo = FakeRepo()
    repo.services = [bill("VB/26-27/0012", "freight", "1700.00")]
    read = await service(repo, Role.VIEWER).get(SHIPMENT)
    assert read.visible is False
    assert read.base_currency == "USD"
    assert [i.category for i in read.items] == list(CATEGORIES)
    for i in read.items:
        assert (i.costed, i.actual, i.fx_rate, i.party_name, i.source_ref, i.vendor_bill_id) == (
            None,
            None,
            None,
            None,
            None,
            None,
        )
    assert read.totals.costed_base is None
    assert read.totals.actual_base is None
    assert read.value_fx_rate is None
    assert repo.calls == []  # no bill was read


async def test_the_supplier_name_needs_supplier_visibility() -> None:
    from app.core.access_policy import FieldClass, HiddenField, SensitiveResource

    repo = FakeRepo()
    repo.services = [bill("VB/26-27/0012", "freight", "1700.00")]
    policy = AccessPolicy.build(
        permissions_for(Role.OWNER),
        [HiddenField(FieldClass.SUPPLIER, SensitiveResource.VENDOR_BILL)],
    )
    read = await service(repo, policy=policy).get(SHIPMENT)
    [freight] = [i for i in read.items if i.category == "freight"]
    assert freight.actual is not None
    assert freight.party_name is None


async def test_an_unknown_or_archived_shipment_is_not_found() -> None:
    with pytest.raises(NotFoundError):
        await service(FakeRepo()).get(uuid.uuid4())


async def test_the_read_runs_one_query_per_source_however_many_bills() -> None:
    repo = FakeRepo()
    repo.services = [bill(f"VB/26-27/{n:04d}", "freight", "10.00") for n in range(40)]
    await service(repo).get(SHIPMENT)
    assert sorted(repo.calls) == sorted(
        ["order_lines", "shipped", "live", "sheet", "goods", "services", "rates"]
    )

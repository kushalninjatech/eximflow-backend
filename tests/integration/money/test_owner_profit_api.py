"""`GET /dashboards/owner/profit` (#670, HOM-04): the profit of the shipments invoiced in the
period, summed from #223's per-shipment margins. One test per acceptance criterion (`test_acN_*`).
Synthetic data only; the clock is frozen at 2026-12-01."""

from __future__ import annotations

import uuid
from collections.abc import Iterator
from decimal import Decimal
from typing import Any

import httpx
import pytest
from sqlalchemy import text

from app.core import clock
from app.core.constants import Role
from app.db.session import tenant_session
from tests.integration.conftest import Workspace, WorkspaceFactory
from tests.integration.money.support import fx_rate
from tests.integration.payments.money_support import allocate, ctx
from tests.integration.payments.support import (
    NOW,
    customer,
    invoice,
    payment,
    sales_order,
    shipment,
)
from tests.integration.payments.test_shipment_costs_api import (
    World,
    bill,
    build,
    service_line,
    to,
)
from tests.integration.payments.test_shipment_costs_api import ok as ok_json
from tests.integration.platform_access.support import create_role, member_with_role
from tests.integration.test_entity_scope_dashboard import ENTITIES, _in, _lut, _restricted

API = "/api/v1"
PROFIT = f"{API}/dashboards/owner/profit"
D = Decimal


@pytest.fixture(autouse=True)
def frozen() -> Iterator[None]:
    with clock.frozen_at(NOW):
        yield


@pytest.fixture
async def usd(make_workspace: WorkspaceFactory) -> Workspace:
    return await make_workspace(country="IN", currency="USD")


@pytest.fixture
async def w(client: httpx.AsyncClient, usd: Workspace) -> World:
    return await build(client, usd, sheet=False)


async def profit(
    client: httpx.AsyncClient, headers: dict[str, str], **params: str
) -> dict[str, Any]:
    return dict(ok_json(await client.get(PROFIT, params=params, headers=headers)))


async def margin(client: httpx.AsyncClient, ws: Workspace, shipment_id: str) -> dict[str, Any]:
    r = await client.get(f"{API}/shipments/{shipment_id}/margin", headers=ws.headers())
    return dict(ok_json(r))


async def set_money_state(ws: Workspace, shipment_id: str, state: str) -> None:
    async with tenant_session(ctx(ws), ws.sessions) as s:
        await s.execute(
            text("UPDATE shipments SET money_state = :st WHERE id = :id"),
            {"st": state, "id": uuid.UUID(shipment_id)},
        )


async def invoiced_shipment(
    client: httpx.AsyncClient,
    ws: Workspace,
    cust: str,
    so_id: str,
    amount: str,
    issue_date: str = "2026-12-01",
) -> dict[str, Any]:
    """A shipment of the order with one issued export invoice of `amount`."""
    made = await shipment(client, ws, cust, so_id)
    await invoice(client, ws, so_id, shipment_id=made["id"], amount=amount, issue_date=issue_date)
    return made


# ---------------------------------------------------------------- AC1


async def test_ac1_totals_equal_the_shipment_margins(
    client: httpx.AsyncClient, w: World, usd: Workspace
) -> None:
    ws = usd
    # s1: invoiced, paid, its freight billed, money track done: not provisional.
    inv = await invoice(
        client, ws, w.order_id, shipment_id=w.s1, amount="1800.00", issue_date="2026-12-01"
    )
    await bill(client, w, service_line("freight", "300.00", to(w.s1, "300.00")))
    receipt = await payment(client, ws, "1800.00", value_date="2026-12-01")
    await allocate(client, ws, receipt["id"], inv["id"], "1800.00")
    await set_money_state(ws, w.s1, "realised")
    # s2: invoiced, not paid yet: provisional.
    await invoice(
        client, ws, w.order_id, shipment_id=w.s2, amount="1200.00", issue_date="2026-12-01"
    )
    # A EUR shipment with no EUR rate: left out of the totals.
    eu_customer = await customer(client, ws)
    eu_order = await sales_order(client, ws, eu_customer, currency="EUR", price="100.0000")
    eu = await invoiced_shipment(client, ws, eu_customer, eu_order["id"], "500.00")
    # Invoiced last month: not in this month's profit.
    old_customer = await customer(client, ws)
    old_order = await sales_order(client, ws, old_customer, price="100.0000")
    await invoiced_shipment(client, ws, old_customer, old_order["id"], "900.00", "2026-11-20")

    m1 = await margin(client, ws, w.s1)
    m2 = await margin(client, ws, w.s2)
    m_eu = await margin(client, ws, eu["id"])
    assert m1["provisional"] is False
    assert m2["provisional"] is True
    assert m_eu["unconverted"] is True or m_eu["actual_margin"] is None

    read = await profit(client, ws.headers())
    assert read["period"] == "month"
    assert read["period_label"] == "This month"
    assert read["date_from"] == "2026-12-01"
    assert read["date_to"] == "2026-12-01"
    assert read["currency"] == "USD"
    assert read["amounts_visible"] is True
    assert (read["shipments"], read["provisional"], read["excluded"]) == (3, 1, 1)
    assert read["truncated"] is False
    expected = D(m1["actual_margin"]) + D(m2["actual_margin"])
    assert D(read["actual_margin"]) == expected == D("2700")  # 1500 + 1200
    assert D(read["revenue"]) == D("1800") + D("1200")
    assert D(read["margin_pct"]) == D("90")
    assert [r["shipment_id"] for r in read["best"]] == [w.s1, w.s2]
    first = read["best"][0]
    assert first["href"] == f"/shipments/{first['shipment_id']}/money"
    assert first["provisional"] is False

    # The fiscal quarter (Oct-Dec) and year (from April) also hold last month's shipment; an
    # unknown period is a 422.
    assert (await profit(client, ws.headers(), period="quarter"))["shipments"] == 4
    year = await profit(client, ws.headers(), period="year")
    assert year["period_label"] == "This financial year"
    assert year["shipments"] == 4
    bad = await client.get(PROFIT, params={"period": "decade"}, headers=ws.headers())
    assert bad.status_code == 422


async def test_no_shipments_gives_zeros_and_empty_lists(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    read = await profit(client, ws.headers())
    assert (read["shipments"], read["provisional"], read["excluded"]) == (0, 0, 0)
    assert read["truncated"] is False
    assert read["actual_margin"] == "0.0000"
    assert read["revenue"] == "0.0000"
    assert read["margin_pct"] is None
    assert read["best"] == []
    assert read["worst"] == []


# ---------------------------------------------------------------- AC2


async def test_ac2_best_worst_and_cap(client: httpx.AsyncClient, ws: Workspace) -> None:
    await fx_rate(client, ws, "USD", "INR", "84", "2026-11-30")
    cust = await customer(client, ws)
    so = await sales_order(client, ws, cust, price="100.0000")
    refs: dict[str, str] = {}
    for amount in ("700", "100", "500", "300", "600", "200", "400"):
        made = await invoiced_shipment(client, ws, cust, so["id"], f"{amount}.00")
        refs[amount] = made["id"]
    read = await profit(client, ws.headers())
    assert read["shipments"] == 7
    assert read["excluded"] == 0
    assert [r["shipment_id"] for r in read["best"]] == [
        refs[a] for a in ["700", "600", "500", "400", "300"]
    ]
    assert [r["shipment_id"] for r in read["worst"]] == [
        refs[a] for a in ["100", "200", "300", "400", "500"]
    ]
    assert read["best"][0]["actual_margin"] == f"{700 * 84}.0000"
    assert D(read["actual_margin"]) == D(2800 * 84)
    assert read["truncated"] is False

    # 201 qualify: 200 are computed (the 7 above and 193 copies of one of them).
    clones = 201 - 7
    async with tenant_session(ctx(ws), ws.sessions) as s:
        for table, skip in (
            ("shipments", {"id", "ref"}),
            ("invoices", {"id", "ref", "shipment_id"}),
        ):
            cols = (
                (
                    await s.execute(
                        text(
                            "SELECT column_name FROM information_schema.columns"
                            " WHERE table_schema = 'public' AND table_name = :t"
                            " ORDER BY ordinal_position"
                        ),
                        {"t": table},
                    )
                )
                .scalars()
                .all()
            )
            keep = ", ".join(c for c in cols if c not in skip)
            qualified = ", ".join(f"{table}.{c}" for c in cols if c not in skip)
            if table == "shipments":
                await s.execute(
                    text(
                        f"INSERT INTO shipments (id, ref, {keep})"
                        f" SELECT gen_random_uuid(), 'CLN-' || g, {keep}"
                        f" FROM shipments, generate_series(1, :n) g WHERE id = :id"
                    ),
                    {"n": clones, "id": uuid.UUID(refs["700"])},
                )
            else:
                await s.execute(
                    text(
                        f"INSERT INTO invoices (id, ref, shipment_id, {keep})"
                        f" SELECT gen_random_uuid(), 'CLI-' || substr(sh.ref, 5), sh.id, {qualified}"
                        f" FROM invoices JOIN shipments sh ON sh.ref LIKE 'CLN-%'"
                        f" WHERE invoices.shipment_id = :id"
                    ),
                    {"id": uuid.UUID(refs["700"])},
                )
    capped = await profit(client, ws.headers())
    assert capped["truncated"] is True
    assert capped["shipments"] == 200
    assert len(capped["best"]) == len(capped["worst"]) == 5


# ---------------------------------------------------------------- AC3


async def test_ac3_margin_hidden(client: httpx.AsyncClient, w: World, usd: Workspace) -> None:
    ws = usd
    await invoice(
        client, ws, w.order_id, shipment_id=w.s1, amount="1000.00", issue_date="2026-12-01"
    )
    await invoice(
        client, ws, w.order_id, shipment_id=w.s2, amount="500.00", issue_date="2026-12-01"
    )
    blind = await create_role(
        client,
        ws,
        {
            "name": "Seller without margins",
            "permissions": ["tenant:read", "master:read", "trade:read", "finance:read"],
            "hidden_fields": [{"field_class": "margin"}],
        },
    )
    members = [await ws.add_member(Role.VIEWER), await member_with_role(client, ws, blind)]
    for headers in members:
        read = await profit(client, headers)
        assert read["amounts_visible"] is False
        assert read["shipments"] == 2
        assert read["provisional"] is None
        assert read["excluded"] is None
        for field in ("revenue", "actual_margin", "margin_pct"):
            assert read[field] is None, field
        assert read["best"] == []
        assert read["worst"] == []
    # Margins visible but not the costs behind them: the margin read is hidden, so is this.
    no_costs = await create_role(
        client,
        ws,
        {
            "name": "Seller seeing margins, not costs",
            "permissions": ["tenant:read", "master:read", "trade:read", "finance:read"],
            "hidden_fields": [{"field_class": "cost"}],
        },
    )
    costless = await profit(client, await member_with_role(client, ws, no_costs))
    assert costless["amounts_visible"] is False
    assert costless["shipments"] == 2
    assert costless["provisional"] is None
    assert costless["excluded"] is None
    assert costless["actual_margin"] is None
    assert costless["best"] == []
    seen = await profit(client, await ws.add_member(Role.FINANCE))
    assert seen["amounts_visible"] is True
    assert seen["provisional"] is not None
    assert D(seen["actual_margin"]) == D("1500")


# ---------------------------------------------------------------- AC4


async def test_ac4_permission_tenant_and_entity_scope(
    client: httpx.AsyncClient, ws: Workspace, other_ws: Workspace
) -> None:
    await fx_rate(client, ws, "USD", "INR", "84", "2026-11-30")
    entities = ok_json(await client.get(ENTITIES, headers=ws.headers()))["items"]
    a = next(e for e in entities if e["is_default"])["id"]
    b = ok_json(
        await client.post(
            ENTITIES,
            json={
                "code": "GUJ",
                "legal_name": f"Synthetic Gujarat Exports {uuid.uuid4().hex[:6]}",
                "country": "IN",
                "base_currency": "INR",
                "timezone": "Asia/Kolkata",
            },
            headers=ws.headers(),
        ),
        201,
    )["id"]
    await _lut(ws, b)
    made: dict[str, str] = {}
    for entity in (a, b):
        in_entity = _in(ws, entity)
        cust = await customer(client, in_entity)
        so = await sales_order(client, in_entity, cust, price="100.0000")
        made[entity] = (await invoiced_shipment(client, in_entity, cust, so["id"], "1000.00"))["id"]

    both = await profit(client, ws.headers())
    assert both["shipments"] == 2
    for entity in (a, b):
        limited = await profit(client, await _restricted(client, ws, entity))
        assert limited["shipments"] == 1
        assert [r["shipment_id"] for r in limited["best"]] == [made[entity]]

    # Another workspace sees none of it.
    assert (await profit(client, other_ws.headers()))["shipments"] == 0

    nothing = await create_role(
        client, ws, {"name": "Tenant only", "permissions": ["tenant:read"], "hidden_fields": []}
    )
    who = await member_with_role(client, ws, nothing)
    assert (await client.get(PROFIT, headers=who)).status_code == 403
    assert (await client.get(PROFIT)).status_code == 401
    for perm in ("finance:read", "trade:read"):
        role = await create_role(
            client,
            ws,
            {"name": f"Only {perm}", "permissions": ["tenant:read", perm], "hidden_fields": []},
        )
        reader = await member_with_role(client, ws, role)
        assert (await client.get(PROFIT, headers=reader)).status_code == 200, perm

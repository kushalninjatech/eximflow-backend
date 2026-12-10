"""The owner dashboard's figures (#652, HOM-04): export turnover, top buyers, incentives pending,
the pipeline and the attention count. Each equals the report or the alerts count it mirrors.
Synthetic data built through the API; statuses the API doesn't offer are set in the table."""

from __future__ import annotations

import json
import uuid
from collections.abc import Iterator
from decimal import Decimal
from typing import Any

import httpx
import pytest
from sqlalchemy import text

from app.core import clock
from app.core.constants import ActorType, Role
from app.core.tenancy import TenantContext
from app.db.session import tenant_session
from tests.integration.conftest import Workspace, WorkspaceFactory
from tests.integration.money.support import DASHBOARD, fx_rate
from tests.integration.orders_support import PO as PURCHASE_ORDERS
from tests.integration.orders_support import QT, line, sent_quotation
from tests.integration.orders_support import master as order_master
from tests.integration.payments.money_support import note
from tests.integration.payments.support import (
    API,
    INCENTIVES,
    INVOICES,
    NOW,
    SO,
    customer,
    if_match,
    invoice,
    ok,
    party,
    post,
    product,
    sales_order,
    shipment,
)
from tests.integration.test_entity_scope_dashboard import ENTITIES, _in, _lut, _restricted

REPORTS = f"{API}/reports"
ALERTS = f"{API}/alerts"


@pytest.fixture(autouse=True)
def frozen() -> Iterator[None]:
    with clock.frozen_at(NOW):
        yield


def _ctx(ws: Workspace) -> TenantContext:
    return TenantContext(tenant_id=ws.tenant_id, actor_type=ActorType.SYSTEM)


def amounts(figure: dict[str, Any]) -> list[tuple[str, str | None, int]]:
    return [(a["currency"], a["amount"], a["count"]) for a in figure["amounts"]]


async def _report_totals(
    client: httpx.AsyncClient, ws: Workspace, key: str, column: str, filters: dict[str, Any]
) -> list[tuple[str, str]]:
    r = await client.get(
        f"{REPORTS}/{key}", params={"filters": json.dumps(filters)}, headers=ws.headers()
    )
    data = ok(r)
    return [(a["currency"], a["amount"]) for a in data["totals"]["values"][column]]


async def _dashboard(
    client: httpx.AsyncClient, headers: dict[str, str], **params: str
) -> dict[str, Any]:
    return ok(await client.get(DASHBOARD, params=params, headers=headers))


async def _order(
    client: httpx.AsyncClient, ws: Workspace, cust: str, *, currency: str = "USD", **kw: Any
) -> dict[str, Any]:
    """A confirmed order priced at 100 a unit (100,000 in all): room for every invoice below."""
    return await sales_order(client, ws, cust, currency=currency, price="100.0000", **kw)


async def _cancel_invoice(client: httpx.AsyncClient, ws: Workspace, inv: dict[str, Any]) -> None:
    r = await client.post(
        f"{INVOICES}/{inv['id']}/transitions",
        json={"to": "cancelled", "reason": "Raised by mistake"},
        headers=if_match(ws.headers(), inv["version"]),
    )
    assert r.status_code == 200, r.text


# ---------------------------------------------------------------- AC1


async def test_ac1_turnover_matches_the_export_register(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    await fx_rate(client, ws, "USD", "INR", "84", "2026-11-30")
    await fx_rate(client, ws, "EUR", "INR", "90", "2026-11-30")
    us = await customer(client, ws)
    us_so = await _order(client, ws, us)
    await invoice(client, ws, us_so["id"], amount="8000.00", issue_date="2026-12-01")
    earlier = await invoice(client, ws, us_so["id"], amount="4000.00", issue_date="2026-06-15")
    await note(client, ws, earlier["id"], "credit", "500.00")
    await invoice(client, ws, us_so["id"], amount="1000.00", issue_date="2026-12-01", draft=True)
    cancelled = await invoice(client, ws, us_so["id"], amount="900.00", issue_date="2026-12-01")
    await _cancel_invoice(client, ws, cancelled)
    await invoice(
        client, ws, us_so["id"], amount="500.00", issue_date="2026-12-01", kind="proforma"
    )
    await invoice(client, ws, us_so["id"], amount="700.00", issue_date="2026-03-10")
    eu = await customer(client, ws)
    eu_so = await _order(client, ws, eu, currency="EUR")
    await invoice(client, ws, eu_so["id"], amount="2500.00", issue_date="2026-12-01")
    await invoice(client, ws, eu_so["id"], amount="1500.00", issue_date="2026-07-10")

    d = await _dashboard(client, ws.headers())
    t = d["turnover"]
    assert t["fiscal_year_from"] == "2026-04-01"
    assert amounts(t["period"]) == [("EUR", "2500.0000", 1), ("USD", "8000.0000", 1)]
    assert t["period"]["base"] == "897000.0000"  # 8,000 x 84 + 2,500 x 90
    assert amounts(t["fiscal_year"]) == [("EUR", "4000.0000", 2), ("USD", "11500.0000", 2)]
    assert t["fiscal_year"]["base"] == "1326000.0000"
    assert t["period"]["missing_rates"] == t["fiscal_year"]["missing_rates"] == []

    # The same totals as the export register (RPT-09) for the same dates.
    month = await _report_totals(
        client, ws, "export-register", "invoice_value", {"invoice_date": {"from": "2026-12-01"}}
    )
    year = await _report_totals(
        client, ws, "export-register", "invoice_value", {"invoice_date": {"from": "2026-04-01"}}
    )
    assert month == [(c, a) for c, a, _ in amounts(t["period"])]
    assert year == [(c, a) for c, a, _ in amounts(t["fiscal_year"])]


async def test_turnover_period_year_and_a_january_fiscal_year(
    client: httpx.AsyncClient, ws: Workspace, make_workspace: WorkspaceFactory
) -> None:
    await fx_rate(client, ws, "USD", "INR", "84", "2026-11-30")
    cust = await customer(client, ws)
    so = await _order(client, ws, cust)
    await invoice(client, ws, so["id"], amount="300.00", issue_date="2026-12-01")
    await invoice(client, ws, so["id"], amount="200.00", issue_date="2026-08-01")
    year = await _dashboard(client, ws.headers(), period="year")
    assert year["turnover"]["period"] == year["turnover"]["fiscal_year"]
    assert amounts(year["turnover"]["period"]) == [("USD", "500.0000", 2)]
    # No invoices at all: no amounts and a base of zero, as every other figure does.
    jan = await make_workspace(fiscal_year_start_month=1)
    empty = await _dashboard(client, jan.headers())
    assert empty["turnover"]["fiscal_year_from"] == "2026-01-01"
    assert empty["turnover"]["period"]["amounts"] == []
    assert Decimal(empty["turnover"]["period"]["base"]) == 0


# ---------------------------------------------------------------- AC2


async def test_ac2_top_buyers_ranked_in_base(
    client: httpx.AsyncClient, ws: Workspace, make_workspace: WorkspaceFactory
) -> None:
    await fx_rate(client, ws, "USD", "INR", "84", "2026-11-30")
    names: dict[str, str] = {}
    for value in ("1000", "6000", "3000", "5000", "2000", "4000"):
        cust = await customer(client, ws)
        so = await _order(client, ws, cust)
        await invoice(client, ws, so["id"], amount=f"{value}.00", issue_date="2026-09-01")
        names[value] = cust
    buyers = (await _dashboard(client, ws.headers()))["top_buyers"]
    assert [b["party_id"] for b in buyers] == [
        names[v] for v in ("6000", "5000", "4000", "3000", "2000")
    ]
    assert amounts(buyers[0]["turnover"]) == [("USD", "6000.0000", 1)]
    assert buyers[0]["turnover"]["base"] == "504000.0000"
    assert [b["share_pct"] for b in buyers] == [
        "28.5700",
        "23.8100",
        "19.0500",
        "14.2900",
        "9.5200",
    ]
    assert all(b["href"] == f"/parties/{b['party_id']}" and b["name"] for b in buyers)
    sixth = Decimal(100) * Decimal(1000) / Decimal(21000)
    total = sum(Decimal(b["share_pct"]) for b in buyers) + sixth.quantize(Decimal("0.01"))
    assert abs(total - 100) <= Decimal("0.01")

    # A currency without a rate: that buyer comes last, with no base value and no share.
    other = await make_workspace()
    await fx_rate(client, other, "USD", "INR", "84", "2026-11-30")
    big = await customer(client, other)
    await invoice(
        client,
        other,
        (await _order(client, other, big))["id"],
        amount="5000.00",
        issue_date="2026-09-01",
    )
    unrated = await customer(client, other)
    await invoice(
        client,
        other,
        (await _order(client, other, unrated, currency="GBP"))["id"],
        amount="9000.00",
        issue_date="2026-09-01",
    )
    rated, last = (await _dashboard(client, other.headers()))["top_buyers"]
    assert (rated["party_id"], rated["turnover"]["base"]) == (big, "420000.0000")
    assert (last["party_id"], last["turnover"]["base"], last["share_pct"]) == (unrated, None, None)
    assert last["turnover"]["missing_rates"] == ["GBP"]
    assert rated["share_pct"] is None  # the total has no base value


async def test_ranking_without_finance_read_leaks_no_amounts(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    await fx_rate(client, ws, "USD", "INR", "84", "2026-11-30")
    big = await customer(client, ws)  # the larger buyer by value, with one invoice
    await invoice(
        client,
        ws,
        (await _order(client, ws, big))["id"],
        amount="9000.00",
        issue_date="2026-09-01",
    )
    busy = await customer(client, ws)  # smaller by value, with more invoices
    busy_so = await _order(client, ws, busy)
    for _ in range(3):
        await invoice(client, ws, busy_so["id"], amount="1000.00", issue_date="2026-09-01")
    owner = await _dashboard(client, ws.headers())
    assert [b["party_id"] for b in owner["top_buyers"]] == [big, busy]
    ops = await _dashboard(client, await ws.add_member(Role.OPERATIONS))
    assert [b["party_id"] for b in ops["top_buyers"]] == [busy, big]
    assert [amounts(b["turnover"])[0][1] for b in ops["top_buyers"]] == [None, None]


# ---------------------------------------------------------------- AC3


async def _claim(
    client: httpx.AsyncClient,
    ws: Workspace,
    cust: str,
    programme: str,
    expected: str,
    *,
    currency: str = "INR",
    status: str | None = None,
    received: str | None = None,
) -> dict[str, Any]:
    ship = await shipment(client, ws, cust, None)
    made = await post(
        client,
        INCENTIVES,
        {
            "shipment_id": ship["id"],
            "programme_code": programme,
            "declaration_ref": f"SB-{uuid.uuid4().hex[:7]}",
            "declaration_date": "2026-11-20",
            "currency": currency,
            "expected_amount": expected,
        },
        ws.headers(),
    )
    if status is not None:
        async with tenant_session(_ctx(ws), ws.sessions) as session:
            await session.execute(
                text(
                    "UPDATE incentive_claims SET status = :s, received_amount = :r,"
                    " claimed_amount = :c WHERE id = :id"
                ),
                {
                    "s": status,
                    "r": received,
                    "c": expected if status != "eligible" else None,
                    "id": made["id"],
                },
            )
    return made


async def test_ac3_incentives_pending_matches_the_report(
    client: httpx.AsyncClient, ws: Workspace, make_workspace: WorkspaceFactory
) -> None:
    await fx_rate(client, ws, "USD", "INR", "84", "2026-11-30")
    cust = await customer(client, ws)
    await _claim(client, ws, cust, "IGST_REFUND", "1000.00")
    await _claim(client, ws, cust, "IGST_REFUND", "2000.00", status="claimed")
    await _claim(
        client, ws, cust, "IGST_REFUND", "3000.00", status="sanctioned", received="1000.00"
    )
    await _claim(client, ws, cust, "IGST_REFUND", "5000.00", status="received", received="5000.00")
    await _claim(client, ws, cust, "RODTEP", "800.00")
    await _claim(client, ws, cust, "RODTEP", "200.00", currency="USD", status="claimed")

    block = (await _dashboard(client, ws.headers()))["incentives_pending"]
    assert (block["applies"], block["href"]) == (True, "/payments/incentives")
    rows = {r["programme_code"]: r for r in block["programmes"]}
    assert list(rows) == ["IGST_REFUND", "RODTEP"]
    assert rows["IGST_REFUND"]["count"] == 3
    assert rows["IGST_REFUND"]["programme_name"] == "IGST refund on exports"
    assert rows["RODTEP"]["programme_name"] == (
        "RoDTEP (Remission of Duties and Taxes on Exported Products)"
    )
    assert amounts(rows["IGST_REFUND"]["pending"]) == [("INR", "5000.0000", 3)]
    assert amounts(rows["RODTEP"]["pending"]) == [("INR", "800.0000", 1), ("USD", "200.0000", 1)]
    assert amounts(block["total"]) == [("INR", "5800.0000", 4), ("USD", "200.0000", 1)]
    assert block["total"]["base"] == "22600.0000"

    # The report's per-programme `pending` totals say the same.
    for code in rows:
        report_total = await _report_totals(
            client, ws, "incentives-pending", "pending", {"programme": [code]}
        )
        assert report_total == [(c, a) for c, a, _ in amounts(rows[code]["pending"])], code

    # A home pack without programmes: nothing applies.
    sg = await make_workspace(country="SG", currency="SGD")
    none = (await _dashboard(client, sg.headers()))["incentives_pending"]
    assert (none["applies"], none["programmes"]) == (False, [])
    assert none["total"]["amounts"] == []


# ---------------------------------------------------------------- AC4


async def _set_phase(ws: Workspace, shipment_id: str, phase: str) -> None:
    async with tenant_session(_ctx(ws), ws.sessions) as session:
        await session.execute(
            text("UPDATE shipments SET phase = :p WHERE id = :id"),
            {"p": phase, "id": shipment_id},
        )


async def test_ac4_pipeline_counts(client: httpx.AsyncClient, ws: Workspace) -> None:
    m = await order_master(client, ws)
    # Two sent quotations; one of them was revised, so its first revision is superseded.
    await sent_quotation(client, ws, m.customer, [line(m.acetone)])
    first = await sent_quotation(client, ws, m.customer, [line(m.acetone)])
    revised = await client.post(
        f"{QT}/{first['id']}/revise", headers=if_match(ws.headers(), first["version"])
    )
    assert revised.status_code == 201, revised.text
    sent = await client.post(
        f"{QT}/{revised.json()['id']}/transitions", json={"to": "sent"}, headers=ws.headers()
    )
    assert sent.status_code == 200, sent.text

    cust = await customer(client, ws)
    # An order with a purchase order in production.
    producing = await sales_order(client, ws, cust)
    supplier = await party(client, ws, "Gujarat Solvents Synthetic", ["supplier"], country="IN")
    # Two purchase orders in production on the same order still count the order once.
    for _ in range(2):
        po = await post(
            client,
            PURCHASE_ORDERS,
            {
                "supplier_id": supplier,
                "sales_order_id": producing["id"],
                "currency": "INR",
                "lines": [line(await product(client, ws), "100", "10")],
            },
            ws.headers(),
        )
        for step in ("issued", "acknowledged", "in_production"):
            r = await client.post(
                f"{PURCHASE_ORDERS}/{po['id']}/transitions",
                json={"to": step},
                headers=ws.headers(),
            )
            assert r.status_code == 200, r.text
    await sales_order(client, ws, cust)  # nothing yet: ordered
    shipped = await sales_order(client, ws, cust)
    planned = await shipment(client, ws, cust, shipped["id"])  # an active shipment: not ordered
    gone = await sales_order(client, ws, cust)
    r = await client.post(
        f"{SO}/{gone['id']}/transitions",
        json={"to": "cancelled", "reason": "Buyer withdrew"},
        headers=ws.headers(),
    )
    assert r.status_code == 200, r.text
    ready = await shipment(client, ws, cust, None)
    afloat = await shipment(client, ws, cust, None)
    await _set_phase(ws, ready["id"], "pre_shipment")
    await _set_phase(ws, afloat["id"], "in_transit")
    assert planned["phase"] == "planning"

    pipeline = (await _dashboard(client, ws.headers()))["pipeline"]
    assert [(p["stage"], p["label"], p["count"]) for p in pipeline] == [
        ("quoted", "Quoted", 2),
        ("ordered", "Ordered", 1),
        ("in_production", "In production", 1),
        ("ready_to_ship", "Ready to ship", 1),
        ("on_the_water", "On the water", 1),
    ]
    assert [p["href"] for p in pipeline] == [
        "/sales/quotations?status=sent",
        "/sales/orders",
        "/sales/orders",
        "/shipments?phase=pre_shipment",
        "/shipments?phase=in_transit",
    ]


# ---------------------------------------------------------------- AC5


async def test_ac5_attention_equals_the_feed_count(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    # Export proceeds are due nine months after an invoice issued from 2026-06-05 (ADR 0105):
    # on 2027-02-23 one invoice is past its deadline, two fall due within the month.
    with clock.frozen_at(clock.now().replace(year=2027, month=2, day=23)):
        cust = await customer(client, ws)
        so = await sales_order(client, ws, cust)
        passed = await invoice(client, ws, so["id"], amount="100.00", issue_date="2025-01-15")
        near = await invoice(client, ws, so["id"], amount="200.00", issue_date="2026-06-05")
        await invoice(client, ws, so["id"], amount="300.00", issue_date="2026-06-10")
        snooze = await client.post(
            f"{ALERTS}/proceeds_deadline_near:invoice:{near['id']}/snooze",
            json={"days": 3},
            headers=ws.headers(),
        )
        assert snooze.status_code == 200, snooze.text
        counts = ok(await client.get(f"{ALERTS}/count", headers=ws.headers()))
        d = await _dashboard(client, ws.headers())
    assert passed["id"]
    attention = d["attention"]
    assert attention["href"] == "/alerts"
    assert {k: v for k, v in attention.items() if k != "href"} == counts
    assert (counts["total"], counts["critical"], counts["snoozed"]) == (2, 1, 1)


# ---------------------------------------------------------------- AC6


async def _book(
    client: httpx.AsyncClient, ws: Workspace, amount: str, claim: str, *, ready: bool = True
) -> dict[str, Any]:
    """One buyer with an issued export invoice, an open incentive claim, a sent quotation, an
    order with nothing yet and a shipment ready to ship."""
    cust = await customer(client, ws)
    so = await _order(client, ws, cust)
    await invoice(client, ws, so["id"], amount=amount, issue_date="2026-12-01")
    await _claim(client, ws, cust, "IGST_REFUND", claim)
    m = await order_master(client, ws)
    await sent_quotation(client, ws, m.customer, [line(m.acetone)])
    if ready:
        s = await shipment(client, ws, cust, None)
        await _set_phase(ws, s["id"], "pre_shipment")
    return {"customer": cust}


def _counts(d: dict[str, Any]) -> list[int]:
    return [p["count"] for p in d["pipeline"]]


async def test_ac6_visibility_isolation_and_entity_scope(
    client: httpx.AsyncClient, ws: Workspace, other_ws: Workspace
) -> None:
    await fx_rate(client, ws, "USD", "INR", "84", "2026-11-30")
    entities = ok(await client.get(ENTITIES, headers=ws.headers()))["items"]
    a = next(e for e in entities if e["is_default"])["id"]
    b = ok(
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
    in_a, in_b = _in(ws, a), _in(ws, b)
    buyer_a = await _book(client, in_a, "1000.00", "100.00")
    buyer_b = await _book(client, in_b, "2000.00", "300.00")

    owner = await _dashboard(client, ws.headers())
    assert amounts(owner["turnover"]["fiscal_year"]) == [("USD", "3000.0000", 2)]
    assert amounts(owner["incentives_pending"]["total"]) == [("INR", "400.0000", 2)]
    assert _counts(owner) == [2, 2, 0, 2, 0]

    # Without finance:read: counts and names stay, amounts go; the pipeline is whole.
    ops = await _dashboard(client, await ws.add_member(Role.OPERATIONS))
    assert ops["amounts_visible"] is False
    assert amounts(ops["turnover"]["fiscal_year"]) == [("USD", None, 2)]
    assert ops["turnover"]["fiscal_year"]["base"] is None
    assert {x["party_id"] for x in ops["top_buyers"]} == {buyer_a["customer"], buyer_b["customer"]}
    assert all(x["name"] and x["share_pct"] is None for x in ops["top_buyers"])
    assert all(
        x["turnover"]["base"] is None and amounts(x["turnover"])[0][1] is None
        for x in ops["top_buyers"]
    )
    inc = ops["incentives_pending"]
    assert (inc["applies"], inc["programmes"][0]["count"]) == (True, 2)
    assert amounts(inc["total"]) == [("INR", None, 2)]
    assert inc["total"]["base"] is None
    assert _counts(ops) == _counts(owner)

    # Limited to one entity: that entity's records alone.
    mine = await _dashboard(client, await _restricted(client, ws, a))
    theirs = await _dashboard(client, await _restricted(client, ws, b))
    assert amounts(mine["turnover"]["fiscal_year"]) == [("USD", "1000.0000", 1)]
    assert amounts(theirs["turnover"]["fiscal_year"]) == [("USD", "2000.0000", 1)]
    assert [x["party_id"] for x in mine["top_buyers"]] == [buyer_a["customer"]]
    assert [x["party_id"] for x in theirs["top_buyers"]] == [buyer_b["customer"]]
    assert amounts(mine["incentives_pending"]["total"]) == [("INR", "100.0000", 1)]
    assert amounts(theirs["incentives_pending"]["total"]) == [("INR", "300.0000", 1)]
    assert _counts(mine) == _counts(theirs) == [1, 1, 0, 1, 0]

    # Another workspace sees none of it.
    empty = await _dashboard(client, other_ws.headers())
    assert empty["turnover"]["fiscal_year"]["amounts"] == []
    assert empty["top_buyers"] == []
    assert empty["incentives_pending"]["programmes"] == []
    assert _counts(empty) == [0, 0, 0, 0, 0]
    assert empty["attention"]["total"] == 0
    assert (await client.get(DASHBOARD, headers={})).status_code in (401, 403)

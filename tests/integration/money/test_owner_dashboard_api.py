"""The owner dashboard over HTTP (HOM-04, ADR 0123): figures per currency and in the base currency
at the listed rates, the period, proceeds deadlines, shipments at risk, approvals, alerts, what
non-finance roles see, and a fixed number of queries whatever the data. Synthetic data."""

from __future__ import annotations

from collections.abc import Iterator
from typing import Any

import httpx
import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine

from app.core import clock
from app.core.constants import Role
from app.db.session import tenant_session
from tests.integration.conftest import Workspace
from tests.integration.money.support import DASHBOARD, fx_rate, receipt_as_advance
from tests.integration.payments.money_support import allocate, ctx
from tests.integration.payments.support import (
    NOW,
    customer,
    invoice,
    ok,
    payment,
    sales_order,
    shipment,
)
from tests.integration.test_query_counts import counting


@pytest.fixture(autouse=True)
def frozen() -> Iterator[None]:
    with clock.frozen_at(NOW):
        yield


def amounts(figure: dict[str, Any]) -> list[tuple[str, str, int]]:
    return [(a["currency"], a["amount"], a["count"]) for a in figure["amounts"]]


async def _book(client: httpx.AsyncClient, ws: Workspace, n: int) -> None:
    """`n` customers, each with a confirmed order, an overdue and a current invoice, a receipt
    this month, an advance held, and an unmatched receipt."""
    for _ in range(n):
        cust = await customer(client, ws)
        so = await sales_order(client, ws, cust)
        await invoice(
            client, ws, so["id"], amount="1000.00", issue_date="2026-08-01", due_date="2026-08-15"
        )
        await invoice(
            client, ws, so["id"], amount="2000.00", issue_date="2026-11-20", due_date="2026-12-20"
        )
        await payment(client, ws, "500.00", value_date="2026-12-01", payer_party_id=cust)
        await receipt_as_advance(client, ws, so["id"], "300.00", value_date="2026-11-30")


async def test_figures_match_the_records(client: httpx.AsyncClient, ws: Workspace) -> None:
    await fx_rate(client, ws, "USD", "INR", "84", "2026-11-30")
    await _book(client, ws, 1)
    # A EUR order without any rate to INR: its base figures stay empty, never partial.
    eur_cust = await customer(client, ws)
    eur_so = await sales_order(client, ws, eur_cust, currency="EUR")
    await invoice(
        client, ws, eur_so["id"], amount="100.00", issue_date="2026-11-01", due_date="2026-11-05"
    )

    d = ok(await client.get(DASHBOARD, headers=ws.headers()))
    assert (d["base_currency"], d["as_of"], d["amounts_visible"]) == ("INR", "2026-12-01", True)
    assert d["missing_rates"] == ["EUR"]
    assert [(r["currency"], r["rate"], r["rate_date"]) for r in d["rates"]] == [
        ("USD", "84.00000000", "2026-11-30")
    ]
    book = d["order_book"]
    assert (book["open_orders"], book["delayed"], book["unpriced"]) == (2, 0, 0)
    assert amounts(book["value"]) == [("EUR", "12450.0000", 1), ("USD", "12450.0000", 1)]
    assert amounts(book["invoiced"]) == [("EUR", "100.0000", 1), ("USD", "3000.0000", 1)]
    assert amounts(book["balance"]) == [("EUR", "12350.0000", 1), ("USD", "9450.0000", 1)]
    assert (book["balance"]["base"], book["balance"]["missing_rates"]) == (None, ["EUR"])

    cash = d["cash"]
    assert (cash["period"], cash["date_from"], cash["date_to"]) == (
        "month",
        "2026-12-01",
        "2026-12-01",
    )
    assert amounts(cash["received"]) == [("USD", "500.0000", 1)]
    assert cash["received"]["base"] == "42000.0000"
    assert amounts(cash["expected_next_30_days"]) == [("USD", "2000.0000", 1)]
    assert cash["expected_next_30_days"]["base"] == "168000.0000"
    assert amounts(cash["advances_held"]) == [("USD", "300.0000", 1)]
    assert amounts(cash["unmatched_receipts"]) == [("USD", "500.0000", 1)]

    overdue = d["overdue"]
    assert overdue["count"] == 2
    buckets = {b["bucket"]: b for b in overdue["buckets"]}
    assert amounts(buckets["1_30"]["figure"]) == [("EUR", "100.0000", 1)]
    assert amounts(buckets["90_plus"]["figure"]) == [("USD", "1000.0000", 1)]
    assert buckets["90_plus"]["figure"]["base"] == "84000.0000"
    assert overdue["total"]["base"] is None

    codes = [a["code"] for a in d["alerts"]]
    assert codes[0] == "overdue_90_plus"
    assert {"overdue", "fx_rates_missing", "receipts_unmatched"} <= set(codes)
    by_code = {a["code"]: a for a in d["alerts"]}
    assert by_code["overdue_90_plus"]["link"]["href"] == "/payments/ageing?bucket=90_plus"
    # The year: fiscal, from April.
    year = ok(await client.get(DASHBOARD, params={"period": "year"}, headers=ws.headers()))
    assert year["cash"]["date_from"] == "2026-04-01"
    assert amounts(year["cash"]["received"]) == [("USD", "800.0000", 2)]


async def test_proceeds_deadlines_from_the_pack(client: httpx.AsyncClient, ws: Workspace) -> None:
    # India realises export proceeds within months of the invoice date, the period in force on
    # that date (ADR 0105): nine months for an invoice of January 2025, so it is past due; one of
    # last month has 15 or 9 months and is far from its deadline.
    cust = await customer(client, ws)
    so = await sales_order(client, ws, cust)
    old = await invoice(client, ws, so["id"], amount="100.00", issue_date="2025-01-15")
    recent = await invoice(client, ws, so["id"], amount="100.00", issue_date="2026-11-15")
    # Paid, but its realisation (the e-BRC in India) is still open past the deadline.
    paid = await invoice(client, ws, so["id"], amount="50.00", issue_date="2025-02-01")
    p = await payment(client, ws, "50.00", value_date="2025-03-01")
    await allocate(client, ws, p["id"], paid["id"], "50.00")
    d = ok(await client.get(DASHBOARD, headers=ws.headers()))
    proceeds = d["proceeds"]
    assert (proceeds["applies"], proceeds["window_days"], proceeds["passed"]) == (True, 30, 2)
    item, record = proceeds["items"]
    assert (item["invoice_id"], item["source"], item["deadline"], item["days_left"]) == (
        old["id"],
        "invoice",
        "2025-10-15",
        -412,
    )
    assert (record["invoice_id"], record["source"], record["deadline"]) == (
        paid["id"],
        "realisation",
        "2025-11-01",
    )
    assert record["realisation_id"] is not None
    assert (item["amount"], item["href"]) == ("100.0000", f"/payments/invoices/{old['id']}")
    assert recent["id"] not in [i["invoice_id"] for i in proceeds["items"]]
    alert = next(a for a in d["alerts"] if a["code"] == "proceeds_deadline_passed")
    assert (alert["severity"], alert["count"], alert["link"]["href"]) == (
        "critical",
        2,
        "/payments/realisation",
    )


async def test_shipments_at_risk_and_approvals(client: httpx.AsyncClient, ws: Workspace) -> None:
    cust = await customer(client, ws)
    s = await shipment(client, ws, cust, None)
    async with tenant_session(ctx(ws), ws.sessions) as session:
        await session.execute(
            text(
                "UPDATE shipments SET risk_level = 'blocking', risk_reasons = "
                '\'[{"code": "cutoff_missed", "message": "SI cut-off missed"}]\'::jsonb'
                " WHERE id = :id"
            ),
            {"id": s["id"]},
        )
    d = ok(await client.get(DASHBOARD, headers=ws.headers()))
    risk = d["shipments_at_risk"]
    assert (risk["count"], risk["blocking"], risk["watch"]) == (1, 1, 0)
    assert risk["items"][0]["reason"] == "SI cut-off missed"
    alert = next(a for a in d["alerts"] if a["code"] == "shipment_blocking")
    assert alert["link"] == {
        "href": f"/shipments/{s['id']}",
        "subject_type": "shipment",
        "subject_id": s["id"],
    }
    assert alert["severity"] == "critical"
    assert d["approvals"]["count"] >= 0


async def test_non_finance_roles_see_the_order_book_but_no_money(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    await fx_rate(client, ws, "USD", "INR", "84", "2026-11-30")
    await _book(client, ws, 1)
    ops = await ws.add_member(Role.OPERATIONS)
    d = ok(await client.get(DASHBOARD, headers=ops))
    assert d["amounts_visible"] is False
    assert amounts(d["order_book"]["value"]) == [("USD", "12450.0000", 1)]
    assert d["order_book"]["value"]["base"] == "1045800.0000"
    assert amounts(d["cash"]["received"]) == [("USD", None, 1)]  # type: ignore[list-item]
    assert d["cash"]["received"]["base"] is None
    assert d["overdue"]["count"] == 1
    assert "receipts_unmatched" not in [a["code"] for a in d["alerts"]]
    assert (await client.get(DASHBOARD, params={"period": "week"}, headers=ops)).status_code == 422


async def test_a_fixed_number_of_queries_whatever_the_data(
    client: httpx.AsyncClient, ws: Workspace, api_engine: AsyncEngine
) -> None:
    await fx_rate(client, ws, "USD", "INR", "84", "2026-11-30")
    await _book(client, ws, 1)
    with counting(api_engine) as few:
        ok(await client.get(DASHBOARD, headers=ws.headers()))
    await _book(client, ws, 4)
    with counting(api_engine) as many:
        ok(await client.get(DASHBOARD, headers=ws.headers()))
    # Speed comes from the shape of the work, not the machine: a fixed set of aggregate queries
    # (no per-row reads), so wall-clock time isn't asserted on a shared, loaded test machine.
    assert len(many) == len(few), (len(few), len(many))
    assert len(many) <= 60


async def test_another_workspace_sees_only_its_own(
    client: httpx.AsyncClient, ws: Workspace, other_ws: Workspace
) -> None:
    await _book(client, ws, 1)
    d = ok(await client.get(DASHBOARD, headers=other_ws.headers()))
    assert d["order_book"]["open_orders"] == 0
    assert d["cash"]["received"]["amounts"] == []
    assert d["base_currency"] == "EUR"


async def test_an_advance_left_on_a_cancelled_order_is_flagged(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    cust = await customer(client, ws)
    so = await sales_order(client, ws, cust)
    await receipt_as_advance(client, ws, so["id"], "300.00")
    r = await client.post(
        f"/api/v1/orders/sales-orders/{so['id']}/transitions",
        json={"to": "cancelled", "reason": "Buyer withdrew"},
        headers=ws.headers(),
    )
    assert r.status_code == 200, r.text
    d = ok(await client.get(DASHBOARD, headers=ws.headers()))
    alert = next(a for a in d["alerts"] if a["code"] == "advance_on_closed_order")
    assert (alert["severity"], alert["count"]) == ("warning", 1)
    assert d["order_book"]["open_orders"] == 0
    assert amounts(d["cash"]["advances_held"]) == [("USD", "300.0000", 1)]

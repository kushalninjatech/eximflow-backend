"""Invoices (receivables) API: issuing from sales orders, due dates, collection timers, ageing
lists and boards, the Payments summary (frozen clock)."""

from __future__ import annotations

from collections.abc import Iterator
from decimal import Decimal

import httpx
import pytest
from sqlalchemy import text

from app.core import clock
from app.core.constants import ActorType
from app.core.tenancy import TenantContext
from app.db.session import tenant_session
from tests.integration.conftest import Workspace
from tests.integration.payments.support import (
    INVOICES,
    NOW,
    PAYMENTS,
    customer,
    invoice,
    live_lut,
    ok,
    receivable,
    sales_order,
    shipment,
)


@pytest.fixture
async def lut(ws: Workspace) -> None:
    """A live LUT for a test that issues an invoice without the payments helpers (#60)."""
    await live_lut(ws)


@pytest.fixture(autouse=True)
def frozen() -> Iterator[None]:
    with clock.frozen_at(NOW):
        yield


def _ctx(ws: Workspace) -> TenantContext:
    return TenantContext(tenant_id=ws.tenant_id, actor_type=ActorType.SYSTEM)


async def _timers(ws: Workspace, subject_id: str) -> list[tuple[str, str, str]]:
    async with tenant_session(_ctx(ws), ws.sessions) as s:
        rows = (
            await s.execute(
                text(
                    "SELECT kind, status, to_char(due_at AT TIME ZONE 'UTC', 'YYYY-MM-DD')"
                    " FROM timers WHERE subject_id = :id ORDER BY due_at"
                ),
                {"id": subject_id},
            )
        ).all()
    return [(r[0], r[1], r[2]) for r in rows]


async def test_invoice_from_confirmed_order(client: httpx.AsyncClient, ws: Workspace) -> None:
    rec = await receivable(client, ws)
    inv = rec.invoice
    assert inv["ref"].startswith("INV/26-27/")
    assert inv["kind"] == "commercial"
    assert inv["status"] == "open"
    assert inv["currency"] == "USD"
    assert inv["total_amount"] == "12450.0000"
    assert inv["outstanding_amount"] == "12450.0000"
    assert inv["settled_amount"] == "0.0000"
    assert inv["issue_date"] == "2026-12-01"
    # The customer's 30-day terms.
    assert inv["due_date"] == "2026-12-31"
    assert inv["payment_terms_days"] == 30
    assert inv["bucket"] == "current"
    assert inv["pi_number"] == rec.so["pi_number"]
    assert inv["buyer_reference"] == rec.so["customer_po_number"]
    assert inv["amounts_visible"] is True
    assert inv["payment_pattern"]["kind"] == "not_enough_history"
    assert inv["expected_payment_date"] == "2026-12-31"
    # Courtesy note 3 days before, then 1, 15 and 45 days after the due date.
    assert await _timers(ws, inv["id"]) == [
        ("invoice.collection_check", "pending", "2026-12-28"),
        ("invoice.collection_check", "pending", "2027-01-01"),
        ("invoice.collection_check", "pending", "2027-01-15"),
        ("invoice.collection_check", "pending", "2027-02-14"),
    ]


async def test_backdated_invoice_skips_past_timers(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    rec = await receivable(client, ws, issue_date="2026-10-01", payment_terms_days=30)
    assert rec.invoice["due_date"] == "2026-10-31"
    assert rec.invoice["days_overdue"] == 31
    assert rec.invoice["bucket"] == "31_60"
    assert [t[2] for t in await _timers(ws, rec.invoice["id"])] == ["2026-12-15"]


async def test_explicit_due_date_and_shipment_terms(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    cust = await customer(client, ws)
    so = await sales_order(client, ws, cust)
    ship = await shipment(client, ws, cust, so["id"], payment_terms_days=60)
    inv = await invoice(client, ws, so["id"], shipment_id=ship["id"], amount="1000.00")
    assert inv["due_date"] == "2027-01-30"
    assert inv["shipment_id"] == ship["id"]
    inv2 = await invoice(client, ws, so["id"], amount="1000.00", due_date="2026-12-10")
    assert inv2["due_date"] == "2026-12-10"
    assert inv2["payment_terms_days"] is None


async def test_cannot_invoice_more_than_the_order(client: httpx.AsyncClient, ws: Workspace) -> None:
    rec = await receivable(client, ws, amount="12000.00")
    r = await client.post(
        INVOICES, json={"sales_order_id": rec.so["id"], "amount": "451.00"}, headers=ws.headers()
    )
    assert r.status_code == 409
    assert r.json()["details"]["code"] == "over_invoiced"
    rest = await invoice(client, ws, rec.so["id"])
    assert rest["total_amount"] == "450.0000"
    r = await client.post(INVOICES, json={"sales_order_id": rec.so["id"]}, headers=ws.headers())
    assert r.status_code == 409


async def test_draft_order_and_proforma(client: httpx.AsyncClient, ws: Workspace) -> None:
    cust = await customer(client, ws)
    draft = await sales_order(client, ws, cust, status="draft")
    r = await client.post(INVOICES, json={"sales_order_id": draft["id"]}, headers=ws.headers())
    assert r.status_code == 409
    assert r.json()["details"]["code"] == "order_not_invoiceable"
    pi = await sales_order(client, ws, cust, status="pi_issued", advance_pct="30")
    r = await client.post(INVOICES, json={"sales_order_id": pi["id"]}, headers=ws.headers())
    assert r.status_code == 409
    advance = await invoice(client, ws, pi["id"], kind="proforma")
    assert advance["ref"] == pi["pi_number"]
    assert advance["total_amount"] == "3735.0000"
    second = await invoice(client, ws, pi["id"], kind="proforma", amount="100.00")
    assert second["ref"] != pi["pi_number"]


async def test_invoice_validation(client: httpx.AsyncClient, ws: Workspace) -> None:
    cust = await customer(client, ws)
    other = await customer(client, ws)
    so = await sales_order(client, ws, cust)
    ship = await shipment(client, ws, other, None)
    bad = [
        ({"sales_order_id": so["id"], "amount": 10.5}, 422),
        ({"sales_order_id": so["id"], "amount": "10.555"}, 422),
        ({"sales_order_id": so["id"], "due_date": "2026-11-01", "issue_date": "2026-12-01"}, 422),
        ({"sales_order_id": so["id"], "due_date": "2026-12-20", "payment_terms_days": 5}, 422),
        ({"sales_order_id": so["id"], "shipment_id": ship["id"]}, 409),
        ({"sales_order_id": so["id"], "shipment_id": "00000000-0000-0000-0000-000000000000"}, 404),
        ({"sales_order_id": "00000000-0000-0000-0000-000000000000"}, 404),
    ]
    for body, code in bad:
        r = await client.post(INVOICES, json=body, headers=ws.headers())
        assert r.status_code == code, (body, r.text)


@pytest.mark.usefixtures("lut")
async def test_idempotent_invoice_create(client: httpx.AsyncClient, ws: Workspace) -> None:
    cust = await customer(client, ws)
    so = await sales_order(client, ws, cust)
    headers = {**ws.headers(), "Idempotency-Key": "inv-once"}
    body = {"sales_order_id": so["id"], "amount": "100.00"}
    first = ok(await client.post(INVOICES, json=body, headers=headers), 201)
    again = ok(await client.post(INVOICES, json=body, headers=headers), 201)
    assert first["id"] == again["id"]
    r = await client.post(INVOICES, json={**body, "amount": "200.00"}, headers=headers)
    assert r.status_code == 409


async def test_get_and_404(client: httpx.AsyncClient, ws: Workspace) -> None:
    rec = await receivable(client, ws)
    r = await client.get(f"{INVOICES}/{rec.invoice['id']}", headers=ws.headers())
    assert ok(r)["id"] == rec.invoice["id"]
    assert r.headers["ETag"] == 'W/"1"'
    r = await client.get(f"{INVOICES}/00000000-0000-0000-0000-000000000000", headers=ws.headers())
    assert r.status_code == 404


async def _ageing_book(client: httpx.AsyncClient, ws: Workspace) -> dict[str, str]:
    """Invoices in every bucket: due today (current), 30, 31, 90 and 91 days ago."""
    cust = await customer(client, ws)
    so = await sales_order(client, ws, cust, qty="10000")
    made = {}
    for name, due in (
        ("current", "2026-12-01"),
        ("30", "2026-11-01"),
        ("31", "2026-10-31"),
        ("90", "2026-09-02"),
        ("91", "2026-09-01"),
    ):
        inv = await invoice(
            client, ws, so["id"], amount="100.00", issue_date="2026-08-01", due_date=due
        )
        made[name] = inv["id"]
    return made


async def test_bucket_filter_boundaries(client: httpx.AsyncClient, ws: Workspace) -> None:
    made = await _ageing_book(client, ws)
    expected = {
        "current": {"current"},
        "1_30": {"30"},
        "31_60": {"31"},
        "61_90": {"90"},
        "90_plus": {"91"},
    }
    for bucket, names in expected.items():
        page = ok(await client.get(INVOICES, params={"bucket": bucket}, headers=ws.headers()))
        assert {i["id"] for i in page["items"]} == {made[n] for n in names}, bucket
        assert all(i["bucket"] == bucket for i in page["items"])


async def test_board_by_bucket_and_customer(client: httpx.AsyncClient, ws: Workspace) -> None:
    await _ageing_book(client, ws)
    board = ok(
        await client.get(
            INVOICES, params={"group_by": "bucket", "show_empty": "true"}, headers=ws.headers()
        )
    )
    assert [g["key"] for g in board["groups"]] == ["current", "1_30", "31_60", "61_90", "90_plus"]
    assert [g["count"] for g in board["groups"]] == [1, 1, 1, 1, 1]
    assert board["groups"][1]["totals"] == [{"currency": "USD", "amount": "100.0000", "count": 1}]
    assert board["groups"][1]["label"] == "1-30 days late"
    by_customer = ok(
        await client.get(
            INVOICES, params={"group_by": "customer", "limit": 2}, headers=ws.headers()
        )
    )
    (group,) = by_customer["groups"]
    assert group["count"] == 5
    assert len(group["items"]) == 2
    assert group["next_cursor"]
    assert group["payment_pattern"]["kind"] == "not_enough_history"
    rest = ok(
        await client.get(
            INVOICES,
            params={"customer_id": group["key"], "cursor": group["next_cursor"]},
            headers=ws.headers(),
        )
    )
    assert len(rest["items"]) == 3
    r = await client.get(
        INVOICES, params={"group_by": "bucket", "cursor": "x"}, headers=ws.headers()
    )
    assert r.status_code == 400


async def test_summary(client: httpx.AsyncClient, ws: Workspace) -> None:
    await _ageing_book(client, ws)
    await client.post(
        PAYMENTS,
        json={"amount": "75.00", "currency": "USD", "value_date": "2026-12-01"},
        headers=ws.headers(),
    )
    s = ok(await client.get(f"{PAYMENTS}/summary", headers=ws.headers()))
    assert s["amounts_visible"] is True
    assert s["money_in_motion"] == [{"currency": "USD", "amount": "500.0000", "count": 5}]
    assert s["overdue"] == [{"currency": "USD", "amount": "400.0000", "count": 4}]
    assert [a["bucket"] for a in s["ageing"]] == ["current", "1_30", "31_60", "61_90", "90_plus"]
    assert s["unallocated_payments"] == [{"currency": "USD", "amount": "75.0000", "count": 1}]
    assert s["incentives_due"] == []
    assert s["reminders_waiting"] == 0
    assert sum(Decimal(a["amount"]) for a in s["ageing"]) == Decimal(500)

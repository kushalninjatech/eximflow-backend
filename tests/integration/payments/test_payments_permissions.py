"""Who may see and change receivables (ADR 0044): finance reads and writes money; ops and viewers
see invoice status, ageing and realisation steps without amounts; admins read but don't write."""

from __future__ import annotations

from collections.abc import Iterator

import httpx
import pytest

from app.core import clock
from app.core.constants import Role
from tests.integration.conftest import Workspace
from tests.integration.payments.support import (
    FX,
    INCENTIVES,
    INVOICES,
    NOW,
    PAYMENTS,
    REALISATION,
    customer,
    invoice,
    ok,
    payment,
    post,
    receivable,
    sales_order,
)


@pytest.fixture(autouse=True)
def frozen() -> Iterator[None]:
    with clock.frozen_at(NOW):
        yield


async def test_ops_sees_status_but_not_amounts(client: httpx.AsyncClient, ws: Workspace) -> None:
    rec = await receivable(client, ws)
    p = await payment(client, ws, "100.00")
    await post(
        client,
        f"{PAYMENTS}/{p['id']}/allocate",
        {"lines": [{"invoice_id": rec.invoice["id"], "amount": "100.00"}]},
        ws.headers(),
        200,
    )
    ops = await ws.add_member(Role.OPS)
    page = ok(await client.get(INVOICES, headers=ops))
    (row,) = page["items"]
    assert row["status"] == "partially_paid"
    assert row["bucket"] == "current"
    assert row["amounts_visible"] is False
    assert row["total_amount"] is None
    assert row["outstanding_amount"] is None
    detail = ok(await client.get(f"{INVOICES}/{rec.invoice['id']}", headers=ops))
    assert detail["allocations"] == []
    board = ok(await client.get(INVOICES, params={"group_by": "bucket"}, headers=ops))
    assert board["groups"][0]["count"] == 1
    assert board["groups"][0]["totals"] == []
    summary = ok(await client.get(f"{PAYMENTS}/summary", headers=ops))
    assert summary["amounts_visible"] is False
    assert summary["money_in_motion"] == [{"currency": "USD", "amount": None, "count": 1}]
    assert summary["unallocated_payments"] == []
    (realisation,) = ok(await client.get(REALISATION, headers=ops))["items"]
    assert realisation["amount"] is None
    assert realisation["filing_draft"] is None
    assert ok(await client.get(INCENTIVES, headers=ops))["items"] == []


@pytest.mark.parametrize("role", [Role.OPS, Role.VIEWER])
async def test_non_finance_roles_cannot_touch_money(
    client: httpx.AsyncClient, ws: Workspace, role: Role
) -> None:
    rec = await receivable(client, ws)
    p = await payment(client, ws, "1.00")
    headers = await ws.add_member(role)
    denied = [
        ("GET", PAYMENTS, None),
        ("GET", f"{PAYMENTS}/{p['id']}", None),
        ("GET", f"{PAYMENTS}/{p['id']}/suggestions", None),
        ("GET", f"{PAYMENTS}/settings", None),
        ("GET", FX, None),
        ("POST", PAYMENTS, {"amount": "1", "currency": "USD", "value_date": "2026-12-01"}),
        ("POST", INVOICES, {"sales_order_id": rec.so["id"]}),
        ("POST", f"{INVOICES}/{rec.invoice['id']}/reminders", None),
        ("POST", f"{PAYMENTS}/{p['id']}/allocate", {"lines": []}),
        ("POST", FX, {"base": "USD", "quote": "INR", "rate_date": "2026-12-01", "rate": "83"}),
        ("POST", INCENTIVES, {"shipment_id": rec.so["id"], "programme_code": "RODTEP"}),
        ("PUT", f"{PAYMENTS}/settings", {}),
    ]
    for method, url, body in denied:
        r = await client.request(method, url, json=body, headers=headers)
        assert r.status_code == 403, (role, method, url, r.text)
    assert (await client.get(INVOICES, headers=headers)).status_code == 200
    assert (await client.get(f"{PAYMENTS}/summary", headers=headers)).status_code == 200


async def test_finance_can_do_everything_admin_only_reads(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    finance = await ws.add_member(Role.FINANCE)
    admin = await ws.add_member(Role.ADMIN)
    cust = await customer(client, ws)
    so = await sales_order(client, ws, cust)
    inv = await invoice(client, ws, so["id"], headers=finance)
    assert inv["amounts_visible"] is True
    p = await payment(client, ws, "10.00", headers=finance)
    assert ok(await client.get(f"{PAYMENTS}/{p['id']}", headers=admin))["id"] == p["id"]
    r = await client.post(
        PAYMENTS, json={"amount": "1", "currency": "USD", "value_date": "2026-12-01"}, headers=admin
    )
    assert r.status_code == 403


async def test_anonymous_is_refused(client: httpx.AsyncClient) -> None:
    for url in (INVOICES, PAYMENTS, f"{PAYMENTS}/summary", REALISATION, INCENTIVES, FX):
        assert (await client.get(url)).status_code == 401

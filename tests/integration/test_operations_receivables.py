"""The Operations summary's receivables block comes from the payments module (ADR 0063)."""

from __future__ import annotations

import httpx

from app.core.constants import Role
from tests.integration.conftest import Workspace, WorkspaceFactory
from tests.integration.payments.support import receivable

SUMMARY = "/api/v1/operations/summary"


async def test_open_invoice_shows_in_receivables(client: httpx.AsyncClient, ws: Workspace) -> None:
    await receivable(client, ws)
    r = await client.get(SUMMARY, headers=ws.headers())
    assert r.status_code == 200, r.text
    block = r.json()["receivables"]
    assert block["available"] is True
    assert block["amounts_visible"] is True
    assert block["outstanding"] == [{"currency": "USD", "amount": "12450.0000", "count": 1}]
    assert block["overdue_invoices"] == 0
    assert block["message"] == "1 open invoice(s), none overdue."
    assert [b["bucket"] for b in block["ageing"]] == ["current"]


async def test_amounts_are_hidden_without_finance(client: httpx.AsyncClient, ws: Workspace) -> None:
    await receivable(client, ws)
    ops = await ws.add_member(Role.OPS)
    block = (await client.get(SUMMARY, headers=ops)).json()["receivables"]
    assert block["amounts_visible"] is False
    assert block["outstanding"] == [{"currency": "USD", "amount": None, "count": 1}]
    assert all(b["amount"] is None for b in block["ageing"])


async def test_receivables_are_tenant_scoped(
    client: httpx.AsyncClient, make_workspace: WorkspaceFactory
) -> None:
    a, b = await make_workspace(), await make_workspace()
    await receivable(client, b)
    block = (await client.get(SUMMARY, headers=a.headers())).json()["receivables"]
    assert block["outstanding"] == []

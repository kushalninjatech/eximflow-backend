"""Undoing a payment match (ADR 0102): balances restored exactly, the match kept as reversed, its
realisation cancelled (or the undo refused once realisation moved on), redo, If-Match, roles."""

from __future__ import annotations

from collections.abc import Iterator
from typing import Any

import httpx
import pytest

from app.core import clock
from app.core.constants import Role
from tests.integration.conftest import Workspace
from tests.integration.payments.money_support import allocate, get, rows, scalar, undo
from tests.integration.payments.support import (
    INVOICES,
    NOW,
    PAYMENTS,
    REALISATION,
    customer,
    if_match,
    invoice,
    ok,
    payment,
    post,
    sales_order,
    shipment,
)


@pytest.fixture(autouse=True)
def frozen() -> Iterator[None]:
    with clock.frozen_at(NOW):
        yield


async def _matched(client: httpx.AsyncClient, ws: Workspace) -> dict[str, Any]:
    """USD 12,450.00 invoice on a shipment, paid 12,405.00 with 45.00 accepted as charges."""
    cust = await customer(client, ws)
    so = await sales_order(client, ws, cust)
    ship = await shipment(client, ws, cust, so["id"])
    inv = await invoice(client, ws, so["id"], shipment_id=ship["id"])
    p = await payment(client, ws, "12405.00", bank_reference="FT-UNDO-1")
    result = await allocate(client, ws, p["id"], inv["id"], "12405.00", charges="45.00")
    return {"invoice": inv, "payment": result["payment"], "shipment": ship, "result": result}


async def test_undo_restores_everything_exactly(client: httpx.AsyncClient, ws: Workspace) -> None:
    made = await _matched(client, ws)
    p, inv = made["payment"], made["invoice"]
    assert made["result"]["invoices"][0]["status"] == "paid"
    (allocation,) = p["allocations"]
    (record_id,) = made["result"]["realisation_ids"]
    after = await undo(client, ws, p, allocation["id"], reason="Matched to the wrong invoice")
    assert (after["status"], after["allocated_amount"], after["unallocated_amount"]) == (
        "unallocated",
        "0.0000",
        "12405.0000",
    )
    assert after["allocations"] == []
    (reversed_,) = after["reversed_allocations"]
    assert reversed_["id"] == allocation["id"]
    assert reversed_["reversal_reason"] == "Matched to the wrong invoice"
    assert reversed_["reversed_at"] is not None
    reopened = await get(client, f"{INVOICES}/{inv['id']}", ws.headers())
    assert (reopened["status"], reopened["settled_amount"], reopened["outstanding_amount"]) == (
        "open",
        "0.0000",
        "12450.0000",
    )
    assert reopened["settled_on"] is None
    assert [a["id"] for a in reopened["reversed_allocations"]] == [allocation["id"]]
    # Reminders come back for a reopened invoice.
    pending = await scalar(
        ws,
        "SELECT count(*) FROM timers WHERE subject_id = :id AND status = 'pending'",
        id=inv["id"],
    )
    assert pending >= 1
    # The realisation it started is cancelled and leaves the register.
    status = await scalar(ws, "SELECT status FROM realisation_records WHERE id = :id", id=record_id)
    assert status == "cancelled"
    register = await get(client, REALISATION, ws.headers())
    assert record_id not in [r["id"] for r in register["items"]]
    cancelled = await get(client, f"{REALISATION}?status=cancelled", ws.headers())
    assert [r["id"] for r in cancelled["items"]] == [record_id]
    audit = await rows(
        ws,
        "SELECT summary FROM audit_log WHERE subject_id = :id ORDER BY id",
        id=p["id"],
    )
    assert "undone" in audit[-1][0]
    events = await rows(
        ws, "SELECT type FROM domain_events WHERE subject_id = :id ORDER BY id", id=p["id"]
    )
    assert events[-1][0] == "payment.allocation_reversed"


async def test_redo_after_undo(client: httpx.AsyncClient, ws: Workspace) -> None:
    made = await _matched(client, ws)
    p, inv = made["payment"], made["invoice"]
    after = await undo(client, ws, p, p["allocations"][0]["id"])
    redone = await allocate(client, ws, p["id"], inv["id"], "12405.00", charges="45.00")
    assert redone["invoices"][0]["status"] == "paid"
    assert redone["payment"]["status"] == "allocated"
    (new_record,) = redone["realisation_ids"]
    assert new_record not in made["result"]["realisation_ids"]
    assert len(redone["payment"]["reversed_allocations"]) == 1
    assert after["version"] < redone["payment"]["version"]


async def test_undo_part_of_a_split_payment(client: httpx.AsyncClient, ws: Workspace) -> None:
    cust = await customer(client, ws)
    so = await sales_order(client, ws, cust)
    a = await invoice(client, ws, so["id"], amount="1000.00")
    b = await invoice(client, ws, so["id"], amount="500.00")
    p = await payment(client, ws, "1500.00")
    result = ok(
        await client.post(
            f"{PAYMENTS}/{p['id']}/allocate",
            json={
                "lines": [
                    {"invoice_id": a["id"], "amount": "1000.00"},
                    {"invoice_id": b["id"], "amount": "500.00"},
                ]
            },
            headers=ws.headers(),
        )
    )
    to_b = next(x for x in result["payment"]["allocations"] if x["invoice_id"] == b["id"])
    after = await undo(client, ws, result["payment"], to_b["id"])
    assert (after["status"], after["allocated_amount"]) == ("partially_allocated", "1000.0000")
    assert (await get(client, f"{INVOICES}/{a['id']}", ws.headers()))["status"] == "paid"
    assert (await get(client, f"{INVOICES}/{b['id']}", ws.headers()))["status"] == "open"


async def test_undo_is_refused_once_realisation_moved_on(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    made = await _matched(client, ws)
    (record_id,) = made["result"]["realisation_ids"]
    rec = (await get(client, REALISATION, ws.headers()))["items"][0]
    await post(
        client,
        f"{REALISATION}/{record_id}/stages",
        {"stage": "bank_advice", "reference": "IRM-SYN-1"},
        if_match(ws.headers(), rec["version"]),
        200,
    )
    p = made["payment"]
    r = await client.delete(
        f"{PAYMENTS}/{p['id']}/allocations/{p['allocations'][0]['id']}",
        headers=if_match(ws.headers(), p["version"]),
    )
    assert r.status_code == 409
    assert r.json()["details"] == {"code": "realisation_in_progress", "realisation_id": record_id}


async def test_undo_preconditions(client: httpx.AsyncClient, ws: Workspace) -> None:
    made = await _matched(client, ws)
    p = made["payment"]
    url = f"{PAYMENTS}/{p['id']}/allocations/{p['allocations'][0]['id']}"
    assert (await client.delete(url, headers=ws.headers())).status_code == 428
    stale = await client.delete(url, headers=if_match(ws.headers(), p["version"] - 1))
    assert stale.status_code == 412
    missing = await client.delete(
        f"{PAYMENTS}/{p['id']}/allocations/{made['invoice']['id']}",
        headers=if_match(ws.headers(), p["version"]),
    )
    assert missing.status_code == 404
    after = await undo(client, ws, p, p["allocations"][0]["id"])
    again = await client.delete(url, headers=if_match(ws.headers(), after["version"]))
    assert again.status_code == 409
    assert again.json()["details"]["code"] == "allocation_reversed"
    long_reason = await client.delete(
        url, params={"reason": "x" * 501}, headers=if_match(ws.headers(), after["version"])
    )
    assert long_reason.status_code == 422


@pytest.mark.parametrize("role", [Role.OPS, Role.VIEWER, Role.ADMIN])
async def test_only_finance_undoes(client: httpx.AsyncClient, ws: Workspace, role: Role) -> None:
    made = await _matched(client, ws)
    p = made["payment"]
    headers = await ws.add_member(role)
    r = await client.delete(
        f"{PAYMENTS}/{p['id']}/allocations/{p['allocations'][0]['id']}",
        headers=if_match(headers, p["version"]),
    )
    assert r.status_code == 403


async def test_other_workspace_cannot_undo(
    client: httpx.AsyncClient, ws: Workspace, other_ws: Workspace
) -> None:
    made = await _matched(client, ws)
    p = made["payment"]
    r = await client.delete(
        f"{PAYMENTS}/{p['id']}/allocations/{p['allocations'][0]['id']}",
        headers=if_match(other_ws.headers(), p["version"]),
    )
    assert r.status_code == 404
    assert (await get(client, f"{PAYMENTS}/{p['id']}", ws.headers()))["status"] == "allocated"


async def test_undo_re_flags_the_shipment_overdue(client: httpx.AsyncClient, ws: Workspace) -> None:
    cust = await customer(client, ws)
    so = await sales_order(client, ws, cust)
    ship = await shipment(client, ws, cust, so["id"])
    inv = await invoice(
        client,
        ws,
        so["id"],
        shipment_id=ship["id"],
        issue_date="2026-09-01",
        payment_terms_days=30,
    )
    p = await payment(client, ws, "12450.00")
    result = await allocate(client, ws, p["id"], inv["id"], "12450.00")
    await undo(client, ws, result["payment"], result["payment"]["allocations"][0]["id"])
    detail = await get(client, f"/api/v1/shipments/{ship['id']}", ws.headers())
    assert "payment_overdue" in str(detail)

"""Recording an e-invoice reference after payment (#496, ADR 0453; widens ADR 0281 §8): an invoice
paid or part-paid before anyone recorded its reference can get one, once, so its commercial
invoice can then be sent; a second reference on it is refused (status before version). Synthetic
data."""

from __future__ import annotations

import uuid

import httpx
import pytest

from app.core import clock
from tests.integration.conftest import Workspace
from tests.integration.invoice_tax.send_gate_support import (
    INVOICES,
    IRN,
    MESSAGES,
    OTHER_IRN,
    World,
    app,
    assert_refusal,
    count,
    gated_world,
    message,
    ok,
    record_irn,
)
from tests.integration.payments.support import PAYMENTS, payment

__all__ = ["app"]  # the fakes fixture (send_gate_support)


async def _pay(client: httpx.AsyncClient, ws: Workspace, w: World, amount: str) -> str:
    p = await payment(
        client,
        ws,
        amount,
        payer_party_id=w.customer_id,
        value_date=clock.now().date().isoformat(),
    )
    lines = [{"invoice_id": w.invoice["id"], "amount": amount}]
    result = ok(
        await client.post(
            f"{PAYMENTS}/{p['id']}/allocate", json={"lines": lines}, headers=ws.headers()
        )
    )
    status: str = result["invoices"][0]["status"]
    return status


async def _recorded_rows(ws: Workspace, invoice_id: str) -> tuple[int, int]:
    audit = await count(
        ws,
        "SELECT count(*) FROM audit_log WHERE subject_type = 'invoice' AND subject_id = :id"
        " AND changes ? 'e_invoice_reference'",
        id=uuid.UUID(invoice_id),
    )
    events = await count(
        ws,
        "SELECT count(*) FROM domain_events WHERE type = 'invoice.e_invoice_recorded'"
        " AND subject_id = :id",
        id=uuid.UUID(invoice_id),
    )
    return audit, events


async def _version(client: httpx.AsyncClient, ws: Workspace, invoice_id: str) -> int:
    version: int = ok(await client.get(f"{INVOICES}/{invoice_id}", headers=ws.headers()))["version"]
    return version


@pytest.mark.parametrize(
    ("amount", "status"),
    [("12450.00", "paid"), ("6000.00", "partially_paid")],
    ids=["paid", "partially_paid"],
)
async def test_ac7_recorded_once_after_payment_then_locked(
    client: httpx.AsyncClient, ws: Workspace, amount: str, status: str
) -> None:
    w = await gated_world(client, ws)
    assert await _pay(client, ws, w, amount) == status
    # Paid without its reference: the CI still can't leave.
    r = await client.post(MESSAGES, json=message(w, [w.ci["id"]]), headers=ws.headers())
    assert_refusal(r, w, [w.ci["id"]])
    assert await _recorded_rows(ws, w.invoice["id"]) == (0, 0)

    version = await _version(client, ws, w.invoice["id"])
    recorded = ok(await record_irn(client, ws, w.invoice["id"], version=version))
    assert (recorded["status"], recorded["e_invoice_reference"]) == (status, IRN)
    assert recorded["e_invoice_scheme"] == "IRN"
    assert recorded["version"] == version + 1
    assert await _recorded_rows(ws, w.invoice["id"]) == (1, 1)

    ok(await client.post(MESSAGES, json=message(w, [w.ci["id"]]), headers=ws.headers()), 201)

    # Once recorded on a paid invoice, it can't be changed: 409 even with a stale If-Match.
    for v in (version + 1, version):
        r = await record_irn(client, ws, w.invoice["id"], reference=OTHER_IRN, version=v)
        assert r.status_code == 409, r.text
        assert r.json()["details"]["code"] == "e_invoice_locked"
    detail = ok(await client.get(f"{INVOICES}/{w.invoice['id']}", headers=ws.headers()))
    assert (detail["e_invoice_reference"], detail["version"]) == (IRN, version + 1)
    assert await _recorded_rows(ws, w.invoice["id"]) == (1, 1)


async def test_ac7_open_invoices_can_still_correct_the_reference(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    w = await gated_world(client, ws)
    ok(await record_irn(client, ws, w.invoice["id"]))
    corrected = ok(await record_irn(client, ws, w.invoice["id"], reference=OTHER_IRN))
    assert (corrected["status"], corrected["e_invoice_reference"]) == ("open", OTHER_IRN)

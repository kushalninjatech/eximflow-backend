"""Choosing a freight quote (ADR 0063): a money decision in Approvals; once approved the outbox
handler `approval.select_freight_quote` marks the quote chosen and drafts the booking request.
The dispatcher no longer fails these items with `no_handler`."""

from __future__ import annotations

import uuid
from datetime import timedelta
from typing import Any

import httpx

from app.clients.messaging.fake import FakeMessagingSender
from app.clients.ratelimit.fake import MemoryRateLimiter
from app.core import clock
from app.services.outbox_dispatcher import OutboxDispatcher
from tests.integration.conftest import Workspace
from tests.integration.tracking.api_support import T0, party, quote_body
from tests.integration.tracking.support import rows

FQ = "/api/v1/freight-quotes"


async def create(client: httpx.AsyncClient, ws: Workspace, **kw: Any) -> dict[str, Any]:
    provider = await party(client, ws, "Synthetic Forwarder", "freight_forwarder")
    r = await client.post(FQ, json=quote_body(provider, **kw), headers=ws.headers())
    assert r.status_code == 201, r.text
    data: dict[str, Any] = r.json()
    return data


async def dispatch(ws: Workspace) -> None:
    await OutboxDispatcher.on_sessions(
        ws.sessions, FakeMessagingSender(), MemoryRateLimiter()
    ).dispatch_tenant(ws.tenant_id)


async def outbox(ws: Workspace, approval_id: str) -> tuple[Any, ...]:
    (row,) = await rows(
        ws,
        "SELECT o.kind, o.status, o.last_error FROM outbox o "
        "JOIN approvals a ON a.outbox_item_id = o.id WHERE a.id = :id",
        id=uuid.UUID(approval_id),
    )
    return tuple(row)


async def test_selection_is_a_decision_with_the_landed_cost(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    q = await create(client, ws)
    r = await client.post(f"{FQ}/{q['id']}/select", headers=ws.headers())
    assert r.status_code == 201, r.text
    result = r.json()
    assert result["route"] == "require_approval"
    assert result["quote"]["status"] == "received"  # nothing changes until approved
    approval = (
        await client.get(f"/api/v1/approvals/{result['approval_id']}", headers=ws.headers())
    ).json()
    assert approval["action_type"] == "select_freight_quote"
    assert approval["money"]["amount"] == q["landed"]["amount"]
    assert approval["money"]["currency"] == "USD"


async def test_approved_selection_marks_the_quote_and_drafts_the_booking(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    q = await create(client, ws)
    sel = (await client.post(f"{FQ}/{q['id']}/select", headers=ws.headers())).json()
    ok = await client.post(
        f"/api/v1/approvals/{sel['approval_id']}/approve", json={}, headers=ws.headers()
    )
    assert ok.status_code == 200, ok.text
    with clock.frozen_at(clock.now() + timedelta(minutes=10)):  # past the undo window
        await dispatch(ws)
    kind, status, error = await outbox(ws, sel["approval_id"])
    assert (kind, status, error) == ("approval.select_freight_quote", "sent", None)
    quote = (await client.get(f"{FQ}/{q['id']}", headers=ws.headers())).json()
    assert quote["status"] == "booking_requested"
    booking = quote["booking_approval_id"]
    assert booking is not None
    (row,) = await rows(
        ws, "SELECT action_type, status FROM approvals WHERE id = :id", id=uuid.UUID(booking)
    )
    assert tuple(row) == ("send_message", "pending")  # the booking itself still needs a person
    # Dispatching again changes nothing (idempotent).
    with clock.frozen_at(clock.now() + timedelta(minutes=20)):
        await dispatch(ws)
    again = (await client.get(f"{FQ}/{q['id']}", headers=ws.headers())).json()
    assert again["booking_approval_id"] == booking


async def test_a_quote_that_expired_before_dispatch_is_refused(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    q = await create(client, ws, valid_until=(T0 + timedelta(days=1)).date().isoformat())
    sel = (await client.post(f"{FQ}/{q['id']}/select", headers=ws.headers())).json()
    await client.post(
        f"/api/v1/approvals/{sel['approval_id']}/approve", json={}, headers=ws.headers()
    )
    with clock.frozen_at(clock.now() + timedelta(days=3)):
        await dispatch(ws)
    kind, status, error = await outbox(ws, sel["approval_id"])
    assert kind == "approval.select_freight_quote"
    assert status == "failed"
    assert error == "refused"
    quote = (await client.get(f"{FQ}/{q['id']}", headers=ws.headers())).json()
    assert quote["status"] == "received"


async def test_expired_or_booked_quotes_cannot_be_selected(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    old = await create(client, ws, valid_until=(T0 - timedelta(days=2)).date().isoformat())
    assert (await client.post(f"{FQ}/{old['id']}/select", headers=ws.headers())).status_code == 409
    q = await create(client, ws)
    await client.post(f"{FQ}/{q['id']}/request-booking", headers=ws.headers())
    assert (await client.post(f"{FQ}/{q['id']}/select", headers=ws.headers())).status_code == 409
    stale = await client.post(
        f"{FQ}/{q['id']}/select", headers={**ws.headers(), "If-Match": 'W/"9"'}
    )
    assert stale.status_code == 412

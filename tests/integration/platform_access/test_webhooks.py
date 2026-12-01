"""Outbound webhooks end to end (SET-19, ADR 0147): a domain event becomes a delivery in the same
transaction; the outbox dispatcher posts it signed (Standard Webhooks) through the real httpx
adapter; failures are retried with backoff and, repeated, turn the subscription off with a
notification; redelivery, test events, secret rotation, cost-hidden roles and isolation."""

from __future__ import annotations

import json
import uuid
from datetime import datetime, timedelta
from typing import Any

import httpx
import pytest
from sqlalchemy import update

from app.clients.messaging.fake import FakeMessagingSender
from app.clients.ratelimit.fake import MemoryRateLimiter
from app.clients.webhooks.http import HttpxWebhookTransport
from app.core import clock
from app.core.constants import ActorType, Role
from app.core.platform_constants import WEBHOOK_DELIVER_KIND
from app.core.tenancy import TenantContext
from app.core.webhook_delivery import verify_delivery
from app.db.session import tenant_session
from app.models.audit import DomainEvent
from app.models.outbox import OutboxItem
from app.repositories.event_hooks import HookScope
from app.services.outbox_dispatcher import DispatchSettings, OutboxDispatcher
from app.services.webhooks.fanout import fan_out
from app.services.webhooks.sender import SenderSettings, WebhookDeliverySender
from tests.integration.conftest import Workspace
from tests.integration.orders_support import SO, master
from tests.integration.platform_access.support import (
    API,
    DELIVERIES,
    HOOKS,
    new_shipment,
    ok,
    problem,
)
from tests.integration.sales.support import GENERATE, confirmed_order

URL = "https://hooks.example.com/eximflow"


class Receiver:
    """A scripted HTTPS endpoint behind httpx.MockTransport: answers from `statuses` (then 200)."""

    def __init__(self, *statuses: int) -> None:
        self.statuses = list(statuses)
        self.requests: list[httpx.Request] = []

    def __call__(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        status = self.statuses.pop(0) if self.statuses else 200
        return httpx.Response(status, text="received" if status < 300 else "boom")


async def public_dns(host: str, port: int) -> list[str]:
    """hooks.example.com resolves to a public address (no network in tests)."""
    return ["93.184.216.34"]


def dispatcher(
    ws: Workspace,
    receiver: Receiver,
    *,
    disable_after: int = 20,
    settings: DispatchSettings | None = None,
) -> OutboxDispatcher:
    sender = WebhookDeliverySender(
        ws.sessions,
        HttpxWebhookTransport(transport=httpx.MockTransport(receiver), resolver=public_dns),
        SenderSettings(timeout_s=5, disable_after=disable_after, min_failing=timedelta(0)),
    )
    return OutboxDispatcher.on_sessions(
        ws.sessions,
        FakeMessagingSender(),
        MemoryRateLimiter(),
        settings=settings or DispatchSettings(),
        actions={WEBHOOK_DELIVER_KIND: sender},
    )


async def subscribe(
    client: httpx.AsyncClient, ws: Workspace, events: list[str], **extra: Any
) -> dict[str, Any]:
    body = {"url": URL, "event_types": events, "role": "operations", **extra}
    data: dict[str, Any] = await ok(await client.post(HOOKS, json=body, headers=ws.headers()), 201)
    return data


async def hold(client: httpx.AsyncClient, ws: Workspace, shipment_id: str) -> None:
    await ok(
        await client.post(
            f"{API}/shipments/{shipment_id}/transitions",
            json={"track": "shipment", "to": "on_hold", "reason": "Buyer asked to wait"},
            headers=ws.headers(),
        )
    )


async def deliveries(client: httpx.AsyncClient, ws: Workspace, sub_id: str) -> list[dict[str, Any]]:
    page = await ok(await client.get(f"{HOOKS}/{sub_id}/deliveries", headers=ws.headers()))
    items: list[dict[str, Any]] = page["items"]
    return items


async def make_due(ws: Workspace) -> None:
    """Time passes: every retry scheduled for later is due now."""
    ctx = TenantContext(tenant_id=ws.tenant_id, actor_type=ActorType.SYSTEM)
    async with tenant_session(ctx, ws.sessions) as s:
        await s.execute(
            update(OutboxItem)
            .where(OutboxItem.kind == WEBHOOK_DELIVER_KIND, OutboxItem.status == "pending")
            .values(next_attempt_at=clock.now() - timedelta(seconds=1))
        )


async def test_subscriptions_validate_url_events_and_role(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    sub = await subscribe(client, ws, ["shipment.track_changed"])
    assert sub["secret"].startswith("whsec_")
    assert sub["secret_hint"].endswith(sub["secret"][-4:])
    assert sub["acts_as"] == {"role": "operations", "custom_role_id": None, "label": "Operations"}
    got = await ok(await client.get(f"{HOOKS}/{sub['id']}", headers=ws.headers()))
    assert "secret" not in got
    for url, code in (
        ("http://hooks.example.com/x", "webhook_url_scheme"),
        ("https://127.0.0.1/x", "webhook_url_private"),
        ("https://user:pw@hooks.example.com/x", "webhook_url_credentials"),
    ):
        r = await client.post(
            HOOKS, json={"url": url, "event_types": ["shipment.created"]}, headers=ws.headers()
        )
        problem(r, 422, code)
    r = await client.post(
        HOOKS, json={"url": URL, "event_types": ["shipment.exploded"]}, headers=ws.headers()
    )
    problem(r, 422, "unknown_event")
    # The default role is viewer: it can't receive invoices.
    r = await client.post(
        HOOKS, json={"url": URL, "event_types": ["invoice.finalized"]}, headers=ws.headers()
    )
    problem(r, 422, "event_not_readable")
    r = await client.post(
        HOOKS,
        json={"url": URL, "event_types": ["shipment.created"], "role": "owner"},
        headers=ws.headers(),
    )
    assert r.status_code == 422
    admin = await ws.add_member(Role.ADMIN)
    r = await client.post(
        HOOKS,
        json={"url": URL, "event_types": ["payment.received"], "role": "finance"},
        headers=admin,
    )
    problem(r, 403, "role_wider_than_you")
    viewer = await ws.add_member(Role.VIEWER)
    assert (await client.get(HOOKS, headers=viewer)).status_code == 403
    catalogue = await ok(await client.get(f"{API}/webhook-events", headers=viewer))
    assert {e["key"] for e in catalogue} >= {"shipment.track_changed", "document.finalized"}


async def test_a_track_change_reaches_the_subscriber_signed(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    sub = await subscribe(client, ws, ["shipment.track_changed"])
    shipment = await new_shipment(client, ws)
    await hold(client, ws, shipment["id"])
    [queued] = await deliveries(client, ws, sub["id"])
    assert queued["status"] == "pending"
    assert queued["event_type"] == "shipment.track_changed"
    receiver = Receiver()
    report = await dispatcher(ws, receiver).dispatch_tenant(ws.tenant_id)
    assert report.sent == 1
    [request] = receiver.requests
    assert str(request.url) == URL
    body = request.content
    verify_delivery(secret=sub["secret"], headers=dict(request.headers), body=body, now=clock.now())
    event = json.loads(body)
    assert event["type"] == "shipment.track_changed"
    assert event["id"] == request.headers["webhook-id"]
    assert event["workspace_id"] == str(ws.tenant_id)
    assert event["data"]["object"] == {
        "type": "shipment",
        "id": shipment["id"],
        "url": f"/api/v1/shipments/{shipment['id']}",
    }
    assert event["data"]["to"] == "on_hold"
    assert event["data"]["track"] == "shipment"
    [done] = await deliveries(client, ws, sub["id"])
    assert done["status"] == "succeeded"
    assert done["last_status_code"] == 200
    detail = await ok(await client.get(f"{DELIVERIES}/{done['id']}", headers=ws.headers()))
    assert detail["payload"] == event
    assert [a["succeeded"] for a in detail["attempt_log"]] == [True]
    assert detail["attempt_log"][0]["response_excerpt"] == "received"
    # Nothing is sent twice.
    assert (await dispatcher(ws, receiver).dispatch_tenant(ws.tenant_id)).claimed == 0


async def test_a_failing_endpoint_is_retried_with_backoff_then_turned_off(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    sub = await subscribe(client, ws, ["shipment.track_changed"])
    shipment = await new_shipment(client, ws)
    await hold(client, ws, shipment["id"])
    receiver = Receiver(500, 502, 503)
    run = dispatcher(ws, receiver, disable_after=3)
    before = clock.now()
    await run.dispatch_tenant(ws.tenant_id)
    [first] = await deliveries(client, ws, sub["id"])
    assert first["status"] == "retrying"
    assert first["attempts"] == 1
    assert first["last_status_code"] == 500
    # Backoff: the next attempt waits (equal jitter around 30 s for the first retry).
    next_at = datetime.fromisoformat(first["next_attempt_at"])
    assert next_at >= before + timedelta(seconds=15)
    assert (await run.dispatch_tenant(ws.tenant_id)).claimed == 0
    await make_due(ws)
    await run.dispatch_tenant(ws.tenant_id)
    await make_due(ws)
    await run.dispatch_tenant(ws.tenant_id)
    assert len(receiver.requests) == 3
    [failed] = await deliveries(client, ws, sub["id"])
    assert failed["status"] == "failed"
    assert failed["attempts"] == 3
    turned_off = await ok(await client.get(f"{HOOKS}/{sub['id']}", headers=ws.headers()))
    assert turned_off["status"] == "disabled"
    assert turned_off["disabled_reason"] == "failing"
    assert turned_off["consecutive_failures"] == 3
    notes = await ok(await client.get(f"{API}/notifications", headers=ws.headers()))
    assert any(n["kind"] == "integration_failed" for n in notes["items"])
    # While off, events don't queue deliveries and redelivery is refused.
    await ok(
        await client.post(
            f"{API}/shipments/{shipment['id']}/transitions",
            json={"track": "shipment", "to": "open", "reason": "Released"},
            headers=ws.headers(),
        )
    )
    assert len(await deliveries(client, ws, sub["id"])) == 1
    problem(
        await client.post(f"{DELIVERIES}/{failed['id']}/redeliver", headers=ws.headers()),
        409,
        "webhook_disabled",
    )
    # Fixed endpoint: enable, redeliver the same event, it arrives.
    enabled = await ok(await client.post(f"{HOOKS}/{sub['id']}/enable", headers=ws.headers()))
    assert enabled["status"] == "active"
    assert enabled["consecutive_failures"] == 0
    again = await ok(
        await client.post(f"{DELIVERIES}/{failed['id']}/redeliver", headers=ws.headers()), 202
    )
    assert again["source"] == "redelivery"
    assert again["event_id"] == failed["event_id"]
    await run.dispatch_tenant(ws.tenant_id)
    assert receiver.requests[-1].headers["webhook-id"] == failed["event_id"]
    redelivered = await ok(await client.get(f"{DELIVERIES}/{again['id']}", headers=ws.headers()))
    assert redelivered["status"] == "succeeded"


async def test_test_events_secret_rotation_and_manual_disable(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    sub = await subscribe(client, ws, ["shipment.created"])
    rotated = await ok(
        await client.post(
            f"{HOOKS}/{sub['id']}/rotate-secret", json={"overlap_hours": 1}, headers=ws.headers()
        )
    )
    assert rotated["secret"] != sub["secret"]
    assert rotated["previous_secret_expires_at"]
    queued = await ok(await client.post(f"{HOOKS}/{sub['id']}/test", headers=ws.headers()), 202)
    assert queued["event_type"] == "webhook.test"
    assert queued["source"] == "test"
    receiver = Receiver()
    await dispatcher(ws, receiver).dispatch_tenant(ws.tenant_id)
    [request] = receiver.requests
    assert len(request.headers["webhook-signature"].split()) == 2
    for secret in (sub["secret"], rotated["secret"]):
        verify_delivery(
            secret=secret, headers=dict(request.headers), body=request.content, now=clock.now()
        )
    off = await ok(await client.post(f"{HOOKS}/{sub['id']}/disable", headers=ws.headers()))
    assert (off["status"], off["disabled_reason"]) == ("disabled", "manual")
    problem(
        await client.post(f"{HOOKS}/{sub['id']}/test", headers=ws.headers()),
        409,
        "webhook_disabled",
    )


async def test_update_needs_if_match_and_archive_cancels_queued_deliveries(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    sub = await subscribe(client, ws, ["shipment.track_changed"])
    url = f"{HOOKS}/{sub['id']}"
    assert (
        await client.patch(url, json={"description": "x"}, headers=ws.headers())
    ).status_code == (428)
    updated = await ok(
        await client.patch(
            url,
            json={"event_types": ["shipment.track_changed", "shipment.created"]},
            headers={**ws.headers(), "If-Match": 'W/"1"'},
        )
    )
    assert updated["version"] == 2
    assert len(updated["event_types"]) == 2
    shipment = await new_shipment(client, ws)
    await hold(client, ws, shipment["id"])
    queued = await deliveries(client, ws, sub["id"])
    assert {d["event_type"] for d in queued} == {"shipment.created", "shipment.track_changed"}
    archived = await ok(await client.delete(url, headers=ws.headers()))
    assert archived["archived_at"] is not None
    assert {d["status"] for d in await deliveries(client, ws, sub["id"])} == {"cancelled"}
    receiver = Receiver()
    await dispatcher(ws, receiver).dispatch_tenant(ws.tenant_id)
    assert receiver.requests == []
    listed = await ok(await client.get(HOOKS, headers=ws.headers()))
    assert sub["id"] not in {s["id"] for s in listed["items"]}


async def test_payloads_follow_the_subscriptions_role(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    """A supplier-cost document reaches only subscriptions whose role may open it."""
    m = await master(client, ws)
    so = await confirmed_order(client, ws, m)
    split = await ok(
        await client.post(f"{SO}/{so['id']}/purchase-orders", headers=ws.headers()), 201
    )
    generated = await ok(
        await client.post(
            GENERATE,
            json={"type": "SUPPLIER_PO", "purchase_order_id": split["purchase_orders"][0]["id"]},
            headers=ws.headers(),
        ),
        201,
    )
    blind = await subscribe(client, ws, ["document.finalized"], role="viewer")
    seeing = await subscribe(client, ws, ["document.finalized"], role="finance")
    ctx = TenantContext(tenant_id=ws.tenant_id, actor_type=ActorType.SYSTEM)
    event = DomainEvent(
        id=uuid.uuid4(),
        tenant_id=ws.tenant_id,
        type="document.issued",
        subject_type="document",
        subject_id=uuid.UUID(generated["document_id"]),
        actor_type="system",
        payload={"document_type_code": "SUPPLIER_PO", "doc_number": "PO-1", "unit_cost": "9"},
    )
    async with tenant_session(ctx, ws.sessions) as s:
        assert await fan_out(HookScope(s), ctx, event) == 1
    assert await deliveries(client, ws, blind["id"]) == []
    [delivered] = await deliveries(client, ws, seeing["id"])
    detail = await ok(await client.get(f"{DELIVERIES}/{delivered['id']}", headers=ws.headers()))
    assert "unit_cost" not in detail["payload"]["data"]
    assert detail["payload"]["data"]["document_type_code"] == "SUPPLIER_PO"


async def test_subscriptions_and_deliveries_stay_in_their_workspace(
    client: httpx.AsyncClient, ws: Workspace, other_ws: Workspace
) -> None:
    mine = await subscribe(client, ws, ["shipment.track_changed"])
    theirs = await subscribe(client, other_ws, ["shipment.track_changed"])
    shipment = await new_shipment(client, ws)
    await hold(client, ws, shipment["id"])
    assert len(await deliveries(client, ws, mine["id"])) == 1
    assert await deliveries(client, other_ws, theirs["id"]) == []
    problem(await client.get(f"{HOOKS}/{mine['id']}", headers=other_ws.headers()), 404)
    [d] = await deliveries(client, ws, mine["id"])
    problem(await client.get(f"{DELIVERIES}/{d['id']}", headers=other_ws.headers()), 404)
    problem(await client.post(f"{DELIVERIES}/{d['id']}/redeliver", headers=other_ws.headers()), 404)


@pytest.mark.parametrize("status", ["pending", "succeeded", "failed", "cancelled", "retrying"])
async def test_the_delivery_log_filters_by_status(
    client: httpx.AsyncClient, ws: Workspace, status: str
) -> None:
    sub = await subscribe(client, ws, ["shipment.track_changed"])
    r = await client.get(
        f"{HOOKS}/{sub['id']}/deliveries", params={"status": status}, headers=ws.headers()
    )
    assert r.status_code == 200
    assert r.json()["items"] == []

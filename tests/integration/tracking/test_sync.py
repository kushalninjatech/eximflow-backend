"""Webhooks (signed, idempotent, tenant routing) and the polling fallback (register, poll, stop,
backoff, leases) for tracking subscriptions."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from pathlib import Path

import httpx
import pytest
from fastapi import FastAPI
from sqlalchemy import text

from app.api.deps import get_tracking_provider_registry
from app.clients.queue.fake import FakeTaskQueue
from app.clients.tracking.base import (
    TrackingError,
    TrackingRejectedError,
    TrackingSnapshot,
    WebhookUpdate,
)
from app.clients.tracking.factory import TrackingProviders
from app.clients.tracking.fake import FakeTrackingProvider, fake_signature
from app.clients.tracking.terminal49 import Terminal49Provider, signature_for
from app.core import clock
from app.core.config import get_settings
from app.core.tracking_constants import SubscriptionStatus
from app.db.session import tenant_session
from app.repositories.tracking_unit import tracking_unit
from app.services.tracking_sync_service import POLL_TENANT_TASK, backoff
from app.services.tracking_wiring import build_tracking_service
from tests.integration.conftest import Workspace
from tests.integration.shipments.helpers import system_ctx
from tests.integration.tracking.support import (
    CONTAINER,
    activate,
    event,
    registry,
    rows,
    seed_shipment,
    snapshot,
    subscribe,
    sync_service,
)

T = clock.now().replace(microsecond=0) - timedelta(days=3)
URL = "/api/v1/webhooks/tracking"
T49_SECRET = "t49-it-secret"
FIXTURES = Path(__file__).resolve().parents[2] / "fixtures" / "tracking"


@pytest.fixture
def fake() -> FakeTrackingProvider:
    return FakeTrackingProvider()


@pytest.fixture
def reg(fake: FakeTrackingProvider) -> TrackingProviders:
    t49 = Terminal49Provider("k", webhook_secret=T49_SECRET, base_url="https://t49.invalid/v2")
    return TrackingProviders({"fake": fake, "terminal49": t49}, "fake")


@pytest.fixture
def wired(app: FastAPI, reg: TrackingProviders) -> FastAPI:
    app.dependency_overrides[get_tracking_provider_registry] = lambda: reg
    return app


def signed(update: WebhookUpdate) -> tuple[bytes, dict[str, str]]:
    body = update.model_dump_json().encode()
    return body, {"X-Fake-Signature": fake_signature(body), "Content-Type": "application/json"}


def departure_update(notification: str, key: str) -> WebhookUpdate:
    return WebhookUpdate(
        notification_id=notification,
        event_name="fake.departed",
        keys=(key,),
        snapshot=snapshot(event("DEPA", T + timedelta(hours=1), key=f"dep-{key}")),
    )


# ---------------------------------------------------------------- webhooks


async def test_signed_webhook_ingests_once_and_replays_are_duplicates(
    wired: FastAPI, client: httpx.AsyncClient, ws: Workspace, reg: TrackingProviders
) -> None:
    s = await seed_shipment(ws, at=T - timedelta(days=5))
    sub = await subscribe(ws, s.id, reg, at=T)
    await activate(ws, sub.id, "ext-webhook-1")
    body, headers = signed(departure_update("n-1", "ext-webhook-1"))

    r = await client.post(f"{URL}/fake", content=body, headers=headers)
    assert r.status_code == 200, r.text
    assert r.json() == {"status": "processed"}
    again = await client.post(f"{URL}/fake", content=body, headers=headers)
    assert again.json() == {"status": "duplicate"}

    events = await rows(
        ws, "SELECT event_code FROM tracking_events WHERE shipment_id = :id", id=s.id
    )
    assert [e[0] for e in events] == ["DEPA"]
    (sub_row,) = await rows(
        ws,
        "SELECT last_webhook_at, next_poll_at, status FROM tracking_subscriptions WHERE id = :id",
        id=sub.id,
    )
    assert sub_row[0] is not None
    # Webhooks work: the next poll is a full interval away.
    assert sub_row[1] > clock.now() + timedelta(hours=5)
    (ops,) = await rows(ws, "SELECT ops_state FROM shipments WHERE id = :id", id=s.id)
    assert ops[0] == "sailed"


async def test_a_new_notification_with_the_same_events_stores_nothing_twice(
    wired: FastAPI, client: httpx.AsyncClient, ws: Workspace, reg: TrackingProviders
) -> None:
    s = await seed_shipment(ws, at=T - timedelta(days=5))
    sub = await subscribe(ws, s.id, reg, at=T)
    await activate(ws, sub.id, "ext-webhook-2")
    for n in ("n-a", "n-b"):
        body, headers = signed(departure_update(n, "ext-webhook-2"))
        assert (await client.post(f"{URL}/fake", content=body, headers=headers)).status_code == 200
    count = await rows(ws, "SELECT count(*) FROM tracking_events WHERE shipment_id = :id", id=s.id)
    assert count[0][0] == 1


@pytest.mark.parametrize(
    "headers",
    [{}, {"X-Fake-Signature": "bad"}, {"X-Fake-Signature": fake_signature(b"other")}],
)
async def test_bad_signatures_are_401(
    wired: FastAPI, client: httpx.AsyncClient, headers: dict[str, str]
) -> None:
    body, _ = signed(departure_update("n-x", "nobody"))
    r = await client.post(f"{URL}/fake", content=body, headers=headers)
    assert r.status_code == 401
    assert r.headers["content-type"].startswith("application/problem+json")


async def test_unknown_provider_is_404_and_garbage_is_400(
    wired: FastAPI, client: httpx.AsyncClient
) -> None:
    assert (await client.post(f"{URL}/nope", content=b"{}")).status_code == 404
    body = b'{"not": "an update"}'
    r = await client.post(
        f"{URL}/fake", content=body, headers={"X-Fake-Signature": fake_signature(body)}
    )
    assert r.status_code == 400


async def test_webhook_for_no_known_subscription_is_ignored(
    wired: FastAPI, client: httpx.AsyncClient
) -> None:
    body, headers = signed(departure_update("n-unknown", "never-subscribed"))
    r = await client.post(f"{URL}/fake", content=body, headers=headers)
    assert r.json() == {"status": "ignored"}


async def test_one_provider_shipment_tracked_by_two_tenants_reaches_both(
    wired: FastAPI,
    client: httpx.AsyncClient,
    ws: Workspace,
    other_ws: Workspace,
    reg: TrackingProviders,
) -> None:
    ids = []
    for w in (ws, other_ws):
        s = await seed_shipment(w, at=T - timedelta(days=5))
        sub = await subscribe(w, s.id, reg, at=T)
        await activate(w, sub.id, "shared-ext")
        ids.append((w, s.id))
    body, headers = signed(departure_update("n-shared", "shared-ext"))
    assert (await client.post(f"{URL}/fake", content=body, headers=headers)).json() == {
        "status": "processed"
    }
    for w, sid in ids:
        found = await rows(
            w, "SELECT count(*) FROM tracking_events WHERE shipment_id = :id", id=sid
        )
        assert found[0][0] == 1


async def test_terminal49_webhook_end_to_end(
    wired: FastAPI, client: httpx.AsyncClient, ws: Workspace, reg: TrackingProviders
) -> None:
    """The synthetic Terminal49 notification, signed like Terminal49 signs it."""
    s = await seed_shipment(ws, at=datetime(2031, 3, 3, tzinfo=UTC) - timedelta(days=5))
    sub = await subscribe(ws, s.id, reg, at=T)
    async with tenant_session(system_ctx(ws), ws.sessions) as session:
        await session.execute(
            text(
                "UPDATE tracking_subscriptions SET provider = 'terminal49', status = 'active',"
                " external_id = 'tr-0001', external_ref = 'shp-0001' WHERE id = :id"
            ),
            {"id": sub.id},
        )
    body = (FIXTURES / "t49_vessel_departed.json").read_bytes()
    bad = await client.post(
        f"{URL}/terminal49", content=body, headers={"X-T49-Webhook-Signature": "0"}
    )
    assert bad.status_code == 401
    r = await client.post(
        f"{URL}/terminal49",
        content=body,
        headers={"X-T49-Webhook-Signature": signature_for(T49_SECRET, body)},
    )
    assert r.json() == {"status": "processed"}
    (ev,) = await rows(
        ws,
        "SELECT event_code, classifier, location_unlocode, location_role, vessel_name,"
        " container_number, container_id IS NOT NULL, provider, raw->>'id'"
        " FROM tracking_events WHERE shipment_id = :id",
        id=s.id,
    )
    assert tuple(ev) == (
        "DEPA",
        "ACT",
        "INNSA",
        "origin",
        "SYNTHETIC STAR",
        CONTAINER,
        True,
        "terminal49",
        "te-0001",
    )
    (pos,) = await rows(
        ws, "SELECT vessel_imo, latitude FROM vessel_positions WHERE shipment_id = :id", id=s.id
    )
    assert pos[0] == "9000001"
    assert str(pos[1]) == "18.700000"


async def test_hint_webhooks_ask_for_a_poll_now(
    wired: FastAPI, client: httpx.AsyncClient, ws: Workspace, reg: TrackingProviders
) -> None:
    s = await seed_shipment(ws, at=T - timedelta(days=5))
    sub = await subscribe(ws, s.id, reg, at=T)
    await activate(ws, sub.id, "ext-hint")
    update = WebhookUpdate(
        notification_id="n-hint",
        event_name="fake.available",
        keys=("ext-hint",),
        snapshot=TrackingSnapshot(status=SubscriptionStatus.ACTIVE),
        needs_fetch=True,
    )
    body, headers = signed(update)
    await client.post(f"{URL}/fake", content=body, headers=headers)
    (row,) = await rows(
        ws, "SELECT next_poll_at FROM tracking_subscriptions WHERE id = :id", id=sub.id
    )
    assert row[0] <= clock.now()


# ---------------------------------------------------------------- polling


async def test_poll_registers_fetches_and_stops(ws: Workspace) -> None:
    fake = FakeTrackingProvider()
    reg = registry(fake)
    s = await seed_shipment(ws, at=T - timedelta(days=5))
    sub = await subscribe(ws, s.id, reg, at=T)
    service = sync_service(ws, reg)
    ctx = system_ctx(ws)

    # 1. A pending subscription is registered with the provider.
    assert ws.tenant_id in await service.tenants_with_due_polls(now=clock.now(), max_tenants=10)
    report = await service.poll_tenant(ctx)
    assert (report.claimed, report.registered) == (1, 1)
    assert fake.subscribed[0].client_ref == str(sub.id)
    (row,) = await rows(
        ws,
        "SELECT status, external_id, next_poll_at FROM tracking_subscriptions WHERE id = :id",
        id=sub.id,
    )
    assert (row[0], row[1]) == ("active", f"fake-{sub.id}")
    assert row[2] > clock.now()
    # Nothing due now.
    assert (await service.poll_tenant(ctx)).claimed == 0

    # 2. When due again (webhooks quiet), the poll fetches and ingests.
    await _due_now(ws, sub.id)
    fake.script(CONTAINER, snapshot(event("DEPA", T + timedelta(hours=2))))
    report = await service.poll_tenant(ctx)
    assert (report.fetched, report.new_events) == (1, 1)
    assert fake.fetched[-1].external_id == f"fake-{sub.id}"

    # 3. Unsubscribe -> the worker tells the provider, then it's stopped.
    async with tracking_unit(ctx, ws.sessions) as u:
        svc = build_tracking_service(ctx, u, providers=reg, settings=get_settings())
        stopping = await svc.unsubscribe(s.id, sub.id)
    assert stopping.status is SubscriptionStatus.STOPPING
    report = await service.poll_tenant(ctx)
    assert report.stopped == 1
    assert len(fake.unsubscribed) == 1
    (row,) = await rows(
        ws, "SELECT status, next_poll_at FROM tracking_subscriptions WHERE id = :id", id=sub.id
    )
    assert (row[0], row[1]) == ("stopped", None)


async def test_poll_failures_back_off_and_rejections_fail(ws: Workspace) -> None:
    fake = FakeTrackingProvider()
    reg = registry(fake)
    s = await seed_shipment(ws, at=T - timedelta(days=5))
    sub = await subscribe(ws, s.id, reg, at=T)
    service = sync_service(ws, reg)
    ctx = system_ctx(ws)

    fake.failures[CONTAINER] = TrackingError("provider down")
    report = await service.poll_tenant(ctx)
    assert report.failed == 1
    (row,) = await rows(
        ws,
        "SELECT status, poll_failures, next_poll_at, failure_reason FROM tracking_subscriptions"
        " WHERE id = :id",
        id=sub.id,
    )
    assert (row[0], row[1], row[3]) == ("pending", 1, "provider down")
    assert row[2] > clock.now() + timedelta(minutes=4)

    await _due_now(ws, sub.id)
    fake.failures[CONTAINER] = TrackingRejectedError("not_found")
    await service.poll_tenant(ctx)
    (row,) = await rows(
        ws, "SELECT status, next_poll_at FROM tracking_subscriptions WHERE id = :id", id=sub.id
    )
    assert (row[0], row[1]) == ("failed", None)


async def test_a_claimed_subscription_is_leased(ws: Workspace) -> None:
    reg = registry()
    s = await seed_shipment(ws, at=T - timedelta(days=5))
    await subscribe(ws, s.id, reg, at=T)
    ctx = system_ctx(ws)
    async with tracking_unit(ctx, ws.sessions) as u:
        claimed = await u.tracking.subscriptions.claim_due(
            now=clock.now(), limit=10, lease=timedelta(minutes=15)
        )
    assert len(claimed) == 1
    # A second worker finds nothing until the lease ends.
    assert (await sync_service(ws, reg).poll_tenant(ctx)).claimed == 0


async def test_fan_out_enqueues_one_task_per_tenant(ws: Workspace) -> None:
    reg = registry()
    s = await seed_shipment(ws, at=T - timedelta(days=5))
    await subscribe(ws, s.id, reg, at=T)
    queue = FakeTaskQueue()
    n = await sync_service(ws, reg).fan_out(queue, max_tenants=500)
    assert n >= 1
    assert any(
        job.task == POLL_TENANT_TASK and job.ctx.tenant_id == ws.tenant_id for job in queue.enqueued
    )


def test_backoff_grows_and_is_capped() -> None:
    cap = timedelta(hours=6)
    assert backoff(1, cap) == timedelta(minutes=5)
    assert backoff(3, cap) == timedelta(minutes=20)
    assert backoff(50, cap) == cap
    assert backoff(4, timedelta(minutes=30)) == timedelta(minutes=30)


async def _due_now(ws: Workspace, sub_id: object) -> None:
    async with tenant_session(system_ctx(ws), ws.sessions) as s:
        await s.execute(
            text(
                "UPDATE tracking_subscriptions SET next_poll_at = now() - interval '1 minute'"
                " WHERE id = :id"
            ),
            {"id": sub_id},
        )

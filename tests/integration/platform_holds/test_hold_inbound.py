"""Inbound items for held workspaces are accepted and parked (#730, ADR 0761): a Composio message
or a lead for a held workspace is stored on a pending `inbound.parked_*` timer and processed by the
first timer dispatch after the hold is released; authentication errors are unchanged; another
workspace, and an unheld one, are never affected."""

from __future__ import annotations

import hashlib
import json
import uuid
from datetime import datetime, timedelta
from typing import Any

import httpx
import pytest
from fastapi import FastAPI
from pydantic import SecretStr
from sqlalchemy import text

from app.api.deps import get_queue
from app.clients.queue.fake import FakeTaskQueue
from app.clients.storage.factory import get_storage
from app.core import clock
from app.core.config import get_settings
from app.core.constants import ActorType, TaskQueueName, TimerStatus
from app.core.integration_constants import WebhookEventStatus
from app.core.order_constants import LEAD_DUPLICATE_WINDOW_DAYS, LeadField
from app.core.platform_ops_constants import (
    HOLD_EXEMPT_TIMER_KINDS,
    ParkedInboundTimer,
    PlatformHold,
)
from app.core.tenancy import TenantContext
from app.db.session import tenant_session
from app.services import inbound_parking
from app.services.inbound_parking import park_lead, register_inbound_parking_timers
from app.services.lead_intake_service import sign
from app.services.timer_dispatch_service import TimerDispatchService
from app.services.timer_handlers import TimerHandlerRegistry, default_registry
from app.services.webhook_service import INGEST_TASK
from app.services.workspace_hold_service import WorkspaceHoldService
from tests.integration.conftest import Workspace
from tests.integration.inbox_support import (
    COMPOSIO_SECRET,
    composio_envelope,
    gmail_data,
    make_connection,
    signed,
)
from tests.integration.test_webhooks_api import webhook_event

pytestmark = pytest.mark.integration

API = "/api/v1"
COMPOSIO_URL = f"{API}/webhooks/composio"
SOURCES = f"{API}/lead-sources"
PARKED = tuple(k.value for k in ParkedInboundTimer)
LEAD: dict[str, Any] = {
    "name": "Anna Synthetic",
    "company": "Acme Synthetic Imports GmbH",
    "email": "buyer@acme-synthetic.example",
    "product": "Basmati rice 1121",
    "quantity": "2 x 20ft",
}
MAPPED = {
    "contact_name": "Anna Synthetic",
    "company": "Acme Synthetic Imports GmbH",
    "email": "buyer@acme-synthetic.example",
    "product": "Basmati rice 1121",
    "quantity": "2 x 20ft",
}


@pytest.fixture
def queue(app: FastAPI, monkeypatch: pytest.MonkeyPatch) -> FakeTaskQueue:
    monkeypatch.setattr(get_settings(), "composio_webhook_secret", SecretStr(COMPOSIO_SECRET))
    fake = FakeTaskQueue()
    app.dependency_overrides[get_queue] = lambda: fake
    return fake


class RecordingLog:
    def __init__(self) -> None:
        self.lines: list[tuple[str, dict[str, Any]]] = []

    def info(self, event: str, **kw: Any) -> None:
        self.lines.append((event, kw))


def _ctx(ws: Workspace) -> TenantContext:
    return TenantContext(tenant_id=ws.tenant_id, actor_type=ActorType.SYSTEM)


async def _rows(ws: Workspace, sql: str, **params: Any) -> list[Any]:
    async with tenant_session(_ctx(ws), ws.sessions) as s:
        return list((await s.execute(text(sql), params)).mappings().all())


async def _count(ws: Workspace, sql: str, **params: Any) -> int:
    (row,) = await _rows(ws, sql, **params)
    return int(next(iter(row.values())))


async def _parked(ws: Workspace, kind: ParkedInboundTimer | None = None) -> list[Any]:
    kinds = [kind.value] if kind else list(PARKED)
    return await _rows(
        ws,
        "SELECT id, kind, subject_type, subject_id, status, due_at, payload, dedupe_key "
        "FROM timers WHERE kind = ANY(:kinds) ORDER BY created_at, id",
        kinds=kinds,
    )


async def _lead_enquiries(ws: Workspace) -> list[Any]:
    return await _rows(
        ws,
        "SELECT id, received_at, lead, lead_duplicates, lead_source_id FROM requirements "
        "WHERE lead IS NOT NULL ORDER BY created_at, id",
    )


async def _lead_events(ws: Workspace) -> int:
    return await _count(ws, "SELECT count(*) FROM domain_events WHERE type = 'lead.received'")


async def _hold(ws: Workspace, hold: PlatformHold = PlatformHold.SUSPENDED) -> None:
    await WorkspaceHoldService(ws.sessions).hold(
        ws.tenant_id, hold, reason="synthetic", actor_label="ops:test"
    )


async def _release(ws: Workspace, hold: PlatformHold = PlatformHold.SUSPENDED) -> None:
    await WorkspaceHoldService(ws.sessions).release(
        ws.tenant_id, expected=hold, note=None, actor_label="ops:test"
    )


async def _source(client: httpx.AsyncClient, ws: Workspace, **body: Any) -> dict[str, Any]:
    """Created through the API, so before the hold (member routes are refused while held)."""
    payload = {"name": f"Website form {uuid.uuid4().hex[:6]}", "kind": "website", **body}
    r = await client.post(SOURCES, json=payload, headers=ws.headers())
    assert r.status_code == 201, r.text
    data: dict[str, Any] = r.json()
    return data


async def _post_lead(
    client: httpx.AsyncClient,
    source: dict[str, Any],
    lead: dict[str, Any] | None = None,
    *,
    raw: bytes | None = None,
    signature: str | None = None,
) -> httpx.Response:
    body = raw if raw is not None else json.dumps(lead if lead is not None else LEAD).encode()
    headers = {
        "Content-Type": "application/json",
        "X-EximFlow-Signature": signature or sign(source["secret"], body),
    }
    return await client.post(f"{API}{source['intake_path']}", content=body, headers=headers)


async def _post_message(
    client: httpx.AsyncClient, account: str, message_id: str
) -> tuple[httpx.Response, bytes, dict[str, str]]:
    body, headers = signed(composio_envelope(account, gmail_data(message_id=message_id)))
    r = await client.post(COMPOSIO_URL, content=body, headers=headers)
    return r, body, headers


def _event_key(event_id: str) -> str:
    return f"webhooks/composio/{hashlib.sha256(event_id.encode()).hexdigest()[:40]}.json"


def _dispatcher(ws: Workspace, recording: FakeTaskQueue) -> TimerDispatchService:
    registry = TimerHandlerRegistry()
    register_inbound_parking_timers(registry, queue=lambda: recording)
    return TimerDispatchService(ws.sessions, registry)


def _no_hold_code(r: httpx.Response) -> None:
    assert "workspace_" not in r.text
    assert "hold" not in r.text.lower()


# ---------------------------------------------------------------- AC1


async def test_composio_message_parked_while_held(
    client: httpx.AsyncClient, ws: Workspace, queue: FakeTaskQueue
) -> None:
    conn_id, account = await make_connection(ws)
    await _hold(ws, PlatformHold.PENDING_APPROVAL)
    before = clock.now()

    r, body, headers = await _post_message(client, account, "gm-held-1")
    assert r.status_code == 200, r.text
    assert r.json() == {"status": "enqueued"}
    assert queue.enqueued == []

    event_id = headers["webhook-id"]
    key = _event_key(event_id)
    assert await get_storage().get(_ctx(ws), key) == body
    event = await webhook_event(ws, event_id)
    assert event is not None
    assert event.status == WebhookEventStatus.ENQUEUED.value

    (timer,) = await _parked(ws)
    assert timer["kind"] == ParkedInboundTimer.MESSAGE.value
    assert timer["subject_type"] == "integration_connection"
    assert timer["subject_id"] == conn_id
    assert timer["status"] == TimerStatus.PENDING.value
    assert before <= timer["due_at"] <= clock.now()
    assert timer["payload"] == {
        "event_key": key,
        "connection_id": str(conn_id),
        "provider": "gmail",
        "trigger_slug": "GMAIL_NEW_GMAIL_MESSAGE",
        "webhook_event_id": event_id,
    }
    assert timer["dedupe_key"] == (
        "inbound.message:" + hashlib.sha256(event_id.encode()).hexdigest()[:40]
    )

    replay = await client.post(COMPOSIO_URL, content=body, headers=headers)
    assert replay.status_code == 200
    assert replay.json() == {"status": "duplicate"}
    assert len(await _parked(ws)) == 1
    assert queue.enqueued == []


# ---------------------------------------------------------------- AC2


async def test_lead_parked_while_held(client: httpx.AsyncClient, ws: Workspace) -> None:
    source = await _source(client, ws)
    token_source = await _source(client, ws, auth_mode="token", kind="marketplace")
    await _hold(ws, PlatformHold.SUSPENDED)
    before = clock.now()

    r = await _post_lead(client, source)
    assert r.status_code == 202, r.text
    assert r.json() == {"status": "accepted"}
    # Token mode: no signature needed, parked the same way.
    t = await client.post(
        f"{API}{token_source['intake_path']}",
        content=json.dumps(LEAD).encode(),
        headers={"Content-Type": "application/json"},
    )
    assert t.status_code == 202, t.text
    assert t.json() == {"status": "accepted"}

    (row,) = await _rows(
        ws, "SELECT last_lead_at FROM lead_sources WHERE id = :id", id=uuid.UUID(source["id"])
    )
    assert row["last_lead_at"] is not None
    assert row["last_lead_at"] >= before

    first, second = await _parked(ws)
    assert [first["subject_id"], second["subject_id"]] == [
        uuid.UUID(source["id"]),
        uuid.UUID(token_source["id"]),
    ]
    assert first["kind"] == ParkedInboundTimer.LEAD.value
    assert first["subject_type"] == "lead_source"
    assert first["status"] == TimerStatus.PENDING.value
    assert first["dedupe_key"] is None
    assert first["due_at"] <= clock.now()
    assert first["payload"]["lead_source_id"] == source["id"]
    assert first["payload"]["values"] == MAPPED
    received = datetime.fromisoformat(first["payload"]["received_at"])
    assert received.utcoffset() == timedelta(0)
    assert before <= received <= clock.now()

    assert await _lead_enquiries(ws) == []
    assert await _lead_events(ws) == 0


# ---------------------------------------------------------------- AC3


async def test_inbound_errors_unchanged_while_held(
    client: httpx.AsyncClient, ws: Workspace, queue: FakeTaskQueue
) -> None:
    _, account = await make_connection(ws)
    source = await _source(client, ws)
    await _hold(ws, PlatformHold.DECLINED)

    body, headers = signed(composio_envelope(account, gmail_data(message_id="gm-bad-sig")))
    bad = await client.post(
        COMPOSIO_URL, content=body, headers={**headers, "webhook-signature": "v1,AAAA"}
    )
    assert bad.status_code == 401, bad.text
    _no_hold_code(bad)

    unknown = await client.post(
        f"{API}/lead-intake/lsk_{'x' * 43}",
        content=json.dumps(LEAD).encode(),
        headers={"Content-Type": "application/json"},
    )
    assert unknown.status_code == 404, unknown.text
    assert unknown.json()["details"]["code"] == "lead_source_not_found"
    _no_hold_code(unknown)

    wrong = await _post_lead(client, source, signature="sha256=" + "0" * 64)
    assert wrong.status_code == 401, wrong.text
    assert wrong.json()["details"]["code"] == "lead_signature_invalid"
    _no_hold_code(wrong)

    garbage = await _post_lead(client, source, raw=b"{not json")
    assert garbage.status_code == 400, garbage.text
    assert garbage.json()["details"]["code"] == "lead_body_invalid"
    _no_hold_code(garbage)

    assert await _parked(ws) == []
    assert queue.enqueued == []
    assert await _lead_enquiries(ws) == []


# ---------------------------------------------------------------- AC4


async def test_parked_items_processed_after_release(
    client: httpx.AsyncClient, ws: Workspace, queue: FakeTaskQueue
) -> None:
    assert set(PARKED) <= default_registry().kinds()  # the production dispatcher claims them
    assert not set(PARKED) & HOLD_EXEMPT_TIMER_KINDS
    _, account = await make_connection(ws)
    source = await _source(client, ws)
    await _hold(ws, PlatformHold.SUSPENDED)

    r, _, _ = await _post_message(client, account, "gm-release-1")
    assert r.json() == {"status": "enqueued"}
    # The same lead twice during the hold: on release one enquiry, the other a duplicate on it.
    for _ in range(2):
        assert (await _post_lead(client, source)).json() == {"status": "accepted"}
    message, lead1, lead2 = await _parked(ws)
    assert [message["kind"], lead1["kind"], lead2["kind"]] == [
        ParkedInboundTimer.MESSAGE.value,
        ParkedInboundTimer.LEAD.value,
        ParkedInboundTimer.LEAD.value,
    ]
    # The lead arrived two hours before release: the enquiry keeps that time.
    arrived = (clock.now() - timedelta(hours=2)).replace(microsecond=0)
    async with tenant_session(_ctx(ws), ws.sessions) as s:
        await s.execute(
            text(
                "UPDATE timers SET payload = jsonb_set(payload, '{received_at}', to_jsonb(CAST(:at AS text))) "
                "WHERE kind = :kind"
            ),
            {"at": arrived.isoformat(), "kind": ParkedInboundTimer.LEAD.value},
        )

    recording = FakeTaskQueue()
    dispatcher = _dispatcher(ws, recording)
    held = await dispatcher.fire_due(_ctx(ws), now=clock.now())
    assert (held.fired, held.failed) == (0, 0)
    assert recording.enqueued == []
    assert {t["status"] for t in await _parked(ws)} == {TimerStatus.PENDING.value}

    await _release(ws, PlatformHold.SUSPENDED)
    report = await dispatcher.fire_due(_ctx(ws), now=clock.now())
    assert (report.fired, report.failed, report.unhandled) == (3, 0, 0)

    (task,) = recording.enqueued
    assert task.task == INGEST_TASK
    assert task.queue is TaskQueueName.INGEST
    assert task.ctx.tenant_id == ws.tenant_id
    assert task.payload == message["payload"]
    assert queue.enqueued == []  # nothing went through the webhook's own queue

    (enquiry,) = await _lead_enquiries(ws)
    assert enquiry["received_at"] == arrived
    assert enquiry["lead_source_id"] == uuid.UUID(source["id"])
    assert enquiry["lead_duplicates"] == 1
    assert enquiry["lead"]["product"] == "Basmati rice 1121"
    assert enquiry["lead"]["via"] == "intake"
    assert await _lead_events(ws) == 1
    assert (
        await _count(
            ws, "SELECT count(*) FROM domain_events WHERE type = 'requirement.lead_duplicate'"
        )
        == 1
    )
    assert {t["status"] for t in await _parked(ws)} == {TimerStatus.FIRED.value}

    # Redelivery: fired timers are never claimed again.
    again = await dispatcher.fire_due(_ctx(ws), now=clock.now())
    assert again.fired == 0
    assert len(recording.enqueued) == 1
    assert len(await _lead_enquiries(ws)) == 1


async def test_parked_items_wait_again_when_held_again(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    source = await _source(client, ws)
    await _hold(ws, PlatformHold.PENDING_APPROVAL)
    assert (await _post_lead(client, source)).json() == {"status": "accepted"}
    await _release(ws, PlatformHold.PENDING_APPROVAL)
    await _hold(ws, PlatformHold.SUSPENDED)
    dispatcher = _dispatcher(ws, FakeTaskQueue())
    assert (await dispatcher.fire_due(_ctx(ws), now=clock.now())).fired == 0
    await _release(ws, PlatformHold.SUSPENDED)
    assert (await dispatcher.fire_due(_ctx(ws), now=clock.now())).fired == 1
    assert len(await _lead_enquiries(ws)) == 1


# ---------------------------------------------------------------- AC5


async def test_parked_lead_dropped_when_source_gone(
    client: httpx.AsyncClient, ws: Workspace, monkeypatch: pytest.MonkeyPatch
) -> None:
    disabled = await _source(client, ws)
    archived = await _source(client, ws)
    await _hold(ws)
    for source in (disabled, archived):
        assert (await _post_lead(client, source)).json() == {"status": "accepted"}
    missing = uuid.UUID("00000000-0000-4000-8000-00000000a730")
    async with tenant_session(_ctx(ws), ws.sessions) as s:
        await park_lead(
            s,
            _ctx(ws),
            lead_source_id=missing,
            values={LeadField.EMAIL: "buyer@acme-synthetic.example"},
            received_at=clock.now(),
        )
        await s.execute(
            text("UPDATE lead_sources SET enabled = false WHERE id = :id"),
            {"id": uuid.UUID(disabled["id"])},
        )
        await s.execute(
            text("UPDATE lead_sources SET archived_at = now() WHERE id = :id"),
            {"id": uuid.UUID(archived["id"])},
        )
    await _release(ws)

    recorder = RecordingLog()
    monkeypatch.setattr(inbound_parking, "log", recorder)
    report = await _dispatcher(ws, FakeTaskQueue()).fire_due(_ctx(ws), now=clock.now())
    assert (report.fired, report.failed) == (3, 0)
    assert await _lead_enquiries(ws) == []
    assert await _lead_events(ws) == 0
    assert {t["status"] for t in await _parked(ws)} == {TimerStatus.FIRED.value}
    dropped = [kw for event, kw in recorder.lines if event == "parked_lead_dropped"]
    assert sorted(dropped, key=lambda kw: str(kw["lead_source_id"])) == sorted(
        [
            {"lead_source_id": disabled["id"]},
            {"lead_source_id": archived["id"]},
            {"lead_source_id": str(missing)},
        ],
        key=lambda kw: str(kw["lead_source_id"]),
    )


# ---------------------------------------------------------------- AC7


async def test_hold_on_a_parks_only_a(
    client: httpx.AsyncClient, ws: Workspace, other_ws: Workspace, queue: FakeTaskQueue
) -> None:
    _, account_a = await make_connection(ws)
    conn_b, account_b = await make_connection(other_ws)
    source_a = await _source(client, ws)
    source_b = await _source(client, other_ws)
    await _hold(ws)

    for account in (account_a, account_b):
        r, _, _ = await _post_message(client, account, "gm-same-message")
        assert r.json() == {"status": "enqueued"}
    for source in (source_a, source_b):
        assert (await _post_lead(client, source)).json() == {"status": "accepted"}

    # B: its message went straight to ingest and its lead is an enquiry already.
    (task,) = queue.enqueued
    assert task.ctx.tenant_id == other_ws.tenant_id
    assert task.payload["connection_id"] == str(conn_b)
    assert len(await _lead_enquiries(other_ws)) == 1
    assert await _parked(other_ws) == []
    # A: both parked, and invisible from B's tenant session (RLS).
    mine = await _parked(ws)
    assert len(mine) == 2
    ids = [t["id"] for t in mine]
    assert await _count(other_ws, "SELECT count(*) FROM timers WHERE id = ANY(:ids)", ids=ids) == 0
    assert await _lead_enquiries(ws) == []

    await _release(ws)
    recording = FakeTaskQueue()
    other = await _dispatcher(other_ws, recording).fire_due(_ctx(other_ws), now=clock.now())
    assert other.fired == 0
    report = await _dispatcher(ws, recording).fire_due(_ctx(ws), now=clock.now())
    assert report.fired == 2
    assert [t.ctx.tenant_id for t in recording.enqueued] == [ws.tenant_id]
    assert len(await _lead_enquiries(ws)) == 1
    assert len(await _lead_enquiries(other_ws)) == 1


# ---------------------------------------------------------------- AC8


async def test_unheld_workspace_unaffected(
    client: httpx.AsyncClient, ws: Workspace, queue: FakeTaskQueue
) -> None:
    conn_id, account = await make_connection(ws)
    source = await _source(client, ws)

    r, _, headers = await _post_message(client, account, "gm-unheld")
    assert r.json() == {"status": "enqueued"}
    (task,) = queue.enqueued
    assert task.task == INGEST_TASK
    assert task.payload["event_key"] == _event_key(headers["webhook-id"])
    assert task.payload["connection_id"] == str(conn_id)

    first = await _post_lead(client, source)
    second = await _post_lead(client, source)
    assert (first.status_code, first.json()) == (202, {"status": "accepted"})
    assert (second.status_code, second.json()) == (202, {"status": "duplicate"})
    (enquiry,) = await _lead_enquiries(ws)
    assert enquiry["lead_duplicates"] == 1
    assert await _lead_events(ws) == 1
    assert await _parked(ws) == []


async def test_retried_lead_is_a_duplicate_after_a_long_hold(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    """The email + product window is measured from when the parked lead arrived, not from the
    release: a lead retried during a hold longer than the 14-day window is still a duplicate."""
    source = await _source(client, ws)
    await _hold(ws)
    for _ in range(2):
        assert (await _post_lead(client, source)).json() == {"status": "accepted"}
    later = clock.now() + timedelta(days=LEAD_DUPLICATE_WINDOW_DAYS + 1)
    with clock.frozen_at(later):
        await _release(ws)
        report = await _dispatcher(ws, FakeTaskQueue()).fire_due(_ctx(ws), now=clock.now())
    assert (report.fired, report.failed) == (2, 0)
    (enquiry,) = await _lead_enquiries(ws)
    assert enquiry["lead_duplicates"] == 1
    assert enquiry["received_at"] < later - timedelta(days=LEAD_DUPLICATE_WINDOW_DAYS)
    assert await _lead_events(ws) == 1

"""Signed webhooks end to end: Composio routing + replay protection + ingest; Clerk provisioning."""

from __future__ import annotations

import base64
import json
import time
import uuid
from typing import Any

import httpx
import pytest
from fastapi import FastAPI
from pydantic import SecretStr
from sqlalchemy import func, select

from app.api.deps import get_queue
from app.clients.composio.fake import FakeComposioClient
from app.clients.queue.fake import FakeTaskQueue
from app.clients.storage.factory import get_storage
from app.clients.storage.fake import FakeStorage
from app.core import tenancy
from app.core.config import get_settings
from app.core.constants import TaskQueueName
from app.core.integration_constants import ConnectionStatus, WebhookEventStatus
from app.core.usage_limits import LimitMode
from app.core.webhook_signing import sign, svix_key
from app.db.session import system_session, tenant_session
from app.models.integration import IntegrationConnection, WebhookEvent
from app.models.message import Message
from app.models.tenant import Tenant
from app.services.intake_service import IntakeService
from app.workers.ingest import ingest_message_body
from tests.integration.conftest import Workspace
from tests.integration.inbox_support import (
    COMPOSIO_SECRET,
    composio_envelope,
    ctx_of,
    gmail_data,
    make_connection,
    signed,
)
from tests.integration.seat_cap_support import set_seat_cap

CLERK_SECRET = "whsec_" + base64.b64encode(b"clerk-integration-secret-0123456").decode()
COMPOSIO_URL = "/api/v1/webhooks/composio"
CLERK_URL = "/api/v1/webhooks/clerk"


@pytest.fixture
def queue(app: FastAPI, monkeypatch: pytest.MonkeyPatch) -> FakeTaskQueue:
    settings = get_settings()
    monkeypatch.setattr(settings, "composio_webhook_secret", SecretStr(COMPOSIO_SECRET))
    monkeypatch.setattr(settings, "auth_webhook_secret", SecretStr(CLERK_SECRET))
    fake = FakeTaskQueue()
    app.dependency_overrides[get_queue] = lambda: fake
    return fake


async def webhook_event(ws: Workspace, event_id: str) -> WebhookEvent | None:
    async with system_session(ws.sessions) as s:
        return (
            await s.execute(select(WebhookEvent).where(WebhookEvent.event_id == event_id))
        ).scalar_one_or_none()


async def message_count(ws: Workspace) -> int:
    async with tenant_session(ctx_of(ws), ws.sessions) as s:
        return int((await s.execute(select(func.count()).select_from(Message))).scalar_one())


async def run_ingest(ws: Workspace, payload: dict[str, Any]) -> dict[str, object]:
    storage = get_storage()
    assert isinstance(storage, FakeStorage)
    service = IntakeService(ws.sessions, storage=storage, composio=FakeComposioClient())
    with tenancy.use(ctx_of(ws)):
        return await ingest_message_body(
            service,
            event_key=str(payload["event_key"]),
            connection_id=str(payload["connection_id"]),
        )


# ---------------------------------------------------------------- Composio


async def test_valid_event_is_recorded_stored_and_enqueued(
    client: httpx.AsyncClient, ws: Workspace, queue: FakeTaskQueue
) -> None:
    conn_id, account = await make_connection(ws)
    body, headers = signed(composio_envelope(account, gmail_data()))
    r = await client.post(COMPOSIO_URL, content=body, headers=headers)
    assert r.status_code == 200, r.text
    assert r.json() == {"status": "enqueued"}
    (task,) = queue.enqueued
    assert task.task == "eximflow.ingest_message"
    assert task.queue is TaskQueueName.INGEST
    assert task.ctx.tenant_id == ws.tenant_id
    assert task.payload["connection_id"] == str(conn_id)
    assert task.payload["trigger_slug"] == "GMAIL_NEW_GMAIL_MESSAGE"
    # Only a storage key travels through the queue, never the message itself.
    assert "Please find" not in json.dumps(task.payload)
    event = await webhook_event(ws, headers["webhook-id"])
    assert event is not None
    assert event.status == WebhookEventStatus.ENQUEUED.value
    async with tenant_session(ctx_of(ws), ws.sessions) as s:
        conn = await s.get(IntegrationConnection, conn_id)
        assert conn is not None
        assert conn.last_event_at is not None
        assert conn.health == "ok"


async def test_replayed_webhook_is_a_no_op_and_ingest_twice_makes_one_message(
    client: httpx.AsyncClient, ws: Workspace, queue: FakeTaskQueue
) -> None:
    _, account = await make_connection(ws)
    body, headers = signed(composio_envelope(account, gmail_data(message_id="gm-replay")))
    first = await client.post(COMPOSIO_URL, content=body, headers=headers)
    replay = await client.post(COMPOSIO_URL, content=body, headers=headers)
    assert first.json() == {"status": "enqueued"}
    assert replay.status_code == 200
    assert replay.json() == {"status": "duplicate"}
    assert len(queue.enqueued) == 1
    event = await webhook_event(ws, headers["webhook-id"])
    assert event is not None
    assert event.attempts == 2

    # Composio redelivers the same message under a NEW webhook id, and the task runs twice.
    body2, headers2 = signed(composio_envelope(account, gmail_data(message_id="gm-replay")))
    assert (await client.post(COMPOSIO_URL, content=body2, headers=headers2)).json() == {
        "status": "enqueued"
    }
    results = [await run_ingest(ws, t.payload) for t in queue.enqueued]
    results.append(await run_ingest(ws, queue.enqueued[0].payload))
    assert [r["status"] for r in results] == ["stored", "duplicate", "duplicate"]
    assert await message_count(ws) == 1


async def test_expired_signature_is_401_and_not_recorded(
    client: httpx.AsyncClient, ws: Workspace, queue: FakeTaskQueue
) -> None:
    _, account = await make_connection(ws)
    body, headers = signed(composio_envelope(account, gmail_data()), at=int(time.time()) - 3600)
    r = await client.post(COMPOSIO_URL, content=body, headers=headers)
    assert r.status_code == 401
    assert await webhook_event(ws, headers["webhook-id"]) is None
    assert queue.enqueued == []


async def test_tampered_body_is_401(
    client: httpx.AsyncClient, ws: Workspace, queue: FakeTaskQueue
) -> None:
    _, account = await make_connection(ws)
    body, headers = signed(composio_envelope(account, gmail_data()))
    r = await client.post(COMPOSIO_URL, content=body.replace(b"gm-1", b"gm-2"), headers=headers)
    assert r.status_code == 401


async def test_unknown_account_is_ignored(
    client: httpx.AsyncClient, ws: Workspace, queue: FakeTaskQueue
) -> None:
    body, headers = signed(composio_envelope("ca_nobody", gmail_data()))
    r = await client.post(COMPOSIO_URL, content=body, headers=headers)
    assert r.json() == {"status": "ignored"}
    assert queue.enqueued == []
    event = await webhook_event(ws, headers["webhook-id"])
    assert event is not None
    assert event.status == WebhookEventStatus.IGNORED.value
    assert (await client.post(COMPOSIO_URL, content=body, headers=headers)).json() == {
        "status": "duplicate"
    }


async def test_disconnected_account_is_ignored(
    client: httpx.AsyncClient, ws: Workspace, queue: FakeTaskQueue
) -> None:
    _, account = await make_connection(ws, status=ConnectionStatus.DISCONNECTED)
    body, headers = signed(composio_envelope(account, gmail_data()))
    assert (await client.post(COMPOSIO_URL, content=body, headers=headers)).json() == {
        "status": "ignored"
    }


async def test_other_event_types_are_ignored_and_expiry_marks_the_connection(
    client: httpx.AsyncClient, ws: Workspace, queue: FakeTaskQueue
) -> None:
    conn_id, account = await make_connection(ws)
    env = composio_envelope(account, {})
    env["type"] = "composio.something.else"
    body, headers = signed(env)
    assert (await client.post(COMPOSIO_URL, content=body, headers=headers)).json() == {
        "status": "ignored"
    }
    env["type"] = "composio.connected_account.expired"
    body, headers = signed(env)
    assert (await client.post(COMPOSIO_URL, content=body, headers=headers)).json() == {
        "status": "processed"
    }
    async with tenant_session(ctx_of(ws), ws.sessions) as s:
        conn = await s.get(IntegrationConnection, conn_id)
        assert conn is not None
        assert conn.status == ConnectionStatus.ERROR.value
    assert queue.enqueued == []


async def test_events_route_to_the_owning_tenant_only(
    client: httpx.AsyncClient, ws: Workspace, other_ws: Workspace, queue: FakeTaskQueue
) -> None:
    _, account_a = await make_connection(ws)
    _, account_b = await make_connection(other_ws)
    for account in (account_a, account_b):
        body, headers = signed(composio_envelope(account, gmail_data()))
        await client.post(COMPOSIO_URL, content=body, headers=headers)
    assert [t.ctx.tenant_id for t in queue.enqueued] == [ws.tenant_id, other_ws.tenant_id]


# ---------------------------------------------------------------- Clerk


def clerk(
    event_type: str, data: dict[str, Any], *, msg_id: str | None = None, at: int | None = None
) -> tuple[bytes, dict[str, str]]:
    body = json.dumps(
        {"type": event_type, "object": "event", "data": data, "timestamp": 1}
    ).encode()
    ts = str(at if at is not None else int(time.time()))
    mid = msg_id or f"msg_{uuid.uuid4().hex[:12]}"
    sig = sign(svix_key(CLERK_SECRET), mid, ts, body)
    return body, {"svix-id": mid, "svix-timestamp": ts, "svix-signature": f"v1,{sig}"}


def org(org_id: str, user_id: str, name: str = "Synthetic Traders") -> dict[str, Any]:
    return {
        "id": org_id,
        "name": name,
        "slug": None,
        "created_by": user_id,
        "public_metadata": {"country": "IN", "base_currency": "INR"},
    }


def membership(
    org_id: str, user_id: str, email: str, *, creator: str | None = None
) -> dict[str, Any]:
    return {
        "id": f"orgmem_{uuid.uuid4().hex[:8]}",
        "role": "org:admin",
        "organization": org(org_id, creator or user_id),
        "public_user_data": {
            "user_id": user_id,
            "identifier": email,
            "first_name": "Synth",
            "last_name": "User",
        },
    }


async def tenant_by_org(sessions: Any, org_id: str) -> Tenant | None:
    async with system_session(sessions) as s:
        return (
            await s.execute(select(Tenant).where(Tenant.external_org_id == org_id))
        ).scalar_one_or_none()


async def test_clerk_provisions_org_owner_and_member(
    client: httpx.AsyncClient, ws: Workspace, queue: FakeTaskQueue
) -> None:
    tag = uuid.uuid4().hex[:8]
    org_id, owner, member = f"org_{tag}", f"user_o{tag}", f"user_m{tag}"

    body, headers = clerk("organization.created", org(org_id, owner))
    r = await client.post(CLERK_URL, content=body, headers=headers)
    assert r.json() == {"status": "processed"}
    tenant = await tenant_by_org(ws.sessions, org_id)
    assert tenant is not None
    assert (tenant.name, tenant.country, tenant.base_currency) == ("Synthetic Traders", "IN", "INR")
    assert (await client.post(CLERK_URL, content=body, headers=headers)).json() == {
        "status": "duplicate"
    }

    body, headers = clerk(
        "organizationMembership.created", membership(org_id, owner, f"{owner}@example.test")
    )
    assert (await client.post(CLERK_URL, content=body, headers=headers)).json() == {
        "status": "processed"
    }
    body, headers = clerk(
        "organizationMembership.created",
        membership(org_id, member, f"{member}@example.test", creator=owner),
    )
    assert (await client.post(CLERK_URL, content=body, headers=headers)).json() == {
        "status": "processed"
    }

    me = await client.get("/api/v1/me", headers={"Authorization": f"Bearer fake:{org_id}:{owner}"})
    assert me.status_code == 200, me.text
    assert me.json()["role"] == "owner"
    viewer = await client.get(
        "/api/v1/me", headers={"Authorization": f"Bearer fake:{org_id}:{member}"}
    )
    assert viewer.json()["role"] == "viewer"

    # Clerk role changes never change our roles; a removal disables access.
    body, headers = clerk(
        "organizationMembership.updated",
        membership(org_id, member, f"{member}@example.test", creator=owner),
    )
    assert (await client.post(CLERK_URL, content=body, headers=headers)).json() == {
        "status": "processed"
    }
    body, headers = clerk(
        "organizationMembership.deleted",
        membership(org_id, member, f"{member}@example.test", creator=owner),
    )
    assert (await client.post(CLERK_URL, content=body, headers=headers)).json() == {
        "status": "processed"
    }
    gone = await client.get(
        "/api/v1/me", headers={"Authorization": f"Bearer fake:{org_id}:{member}"}
    )
    assert gone.status_code == 403
    body, headers = clerk(
        "organizationMembership.created",
        membership(org_id, member, f"{member}@example.test", creator=owner),
    )
    await client.post(CLERK_URL, content=body, headers=headers)
    back = await client.get(
        "/api/v1/me", headers={"Authorization": f"Bearer fake:{org_id}:{member}"}
    )
    assert back.json()["role"] == "viewer"


async def test_clerk_join_over_a_paused_seat_cap_is_409_and_leaves_no_replay_claim(
    client: httpx.AsyncClient, ws: Workspace, queue: FakeTaskQueue
) -> None:
    """#809: the refusal rolls back the replay claim, so Svix's retry is processed afresh."""
    await set_seat_cap(ws.sessions, ws.tenant_id, 1, LimitMode.PAUSE)
    member = f"user_m{uuid.uuid4().hex[:8]}"
    msg_id = f"msg_{uuid.uuid4().hex[:12]}"
    body, headers = clerk(
        "organizationMembership.created",
        membership(ws.org, member, f"{member}@example.test", creator=ws.owner_subject),
        msg_id=msg_id,
    )
    r = await client.post(CLERK_URL, content=body, headers=headers)
    assert r.status_code == 409, r.text
    assert r.json()["details"]["code"] == "seat_limit_reached"
    assert await webhook_event(ws, msg_id) is None
    # Raising the cap and a retry of the same delivery lets the member in.
    await set_seat_cap(ws.sessions, ws.tenant_id, 5, LimitMode.PAUSE)
    r = await client.post(CLERK_URL, content=body, headers=headers)
    assert r.json() == {"status": "processed"}


@pytest.mark.parametrize(
    ("meta", "fiscal_year_start_month"),
    [
        ({"country": "IN", "base_currency": "INR"}, 4),  # April-March (IN pack)
        ({"country": "de", "base_currency": "EUR"}, 1),  # EU pack: calendar year
        ({"country": "BR", "base_currency": "BRL"}, 1),  # no pack of its own: _global
        ({}, 1),  # country unknown until onboarding
    ],
)
async def test_clerk_sign_up_takes_the_fiscal_year_from_the_country_pack(
    client: httpx.AsyncClient,
    ws: Workspace,
    queue: FakeTaskQueue,
    meta: dict[str, str],
    fiscal_year_start_month: int,
) -> None:
    tag = uuid.uuid4().hex[:8]
    org_id, owner = f"org_{tag}", f"user_{tag}"
    body, headers = clerk("organization.created", {**org(org_id, owner), "public_metadata": meta})
    assert (await client.post(CLERK_URL, content=body, headers=headers)).json() == {
        "status": "processed"
    }
    tenant = await tenant_by_org(ws.sessions, org_id)
    assert tenant is not None
    assert tenant.fiscal_year_start_month == fiscal_year_start_month
    body, headers = clerk(
        "organizationMembership.created", membership(org_id, owner, f"{owner}@example.test")
    )
    await client.post(CLERK_URL, content=body, headers=headers)
    auth = {"Authorization": f"Bearer fake:{org_id}:{owner}"}
    preview = await client.get("/api/v1/numbering-series/invoice/preview", headers=auth)
    assert preview.status_code == 200, preview.text
    fy = preview.json()["next_number"].split("/")[1]
    assert ("-" in fy) is (fiscal_year_start_month != 1)


async def test_clerk_membership_before_organization_creates_both(
    client: httpx.AsyncClient, ws: Workspace, queue: FakeTaskQueue
) -> None:
    tag = uuid.uuid4().hex[:8]
    org_id, owner = f"org_{tag}", f"user_{tag}"
    body, headers = clerk(
        "organizationMembership.created", membership(org_id, owner, f"{owner}@example.test")
    )
    assert (await client.post(CLERK_URL, content=body, headers=headers)).json() == {
        "status": "processed"
    }
    body, headers = clerk(
        "organization.updated", {**org(org_id, owner), "name": "Renamed Synthetic"}
    )
    assert (await client.post(CLERK_URL, content=body, headers=headers)).json() == {
        "status": "processed"
    }
    tenant = await tenant_by_org(ws.sessions, org_id)
    assert tenant is not None
    assert tenant.name == "Renamed Synthetic"
    me = await client.get("/api/v1/me", headers={"Authorization": f"Bearer fake:{org_id}:{owner}"})
    assert me.json()["role"] == "owner"


async def test_clerk_user_events_upsert_the_user(
    client: httpx.AsyncClient, ws: Workspace, queue: FakeTaskQueue
) -> None:
    uid = f"user_{uuid.uuid4().hex[:8]}"
    user = {
        "id": uid,
        "first_name": "Asha",
        "last_name": "Synthetic",
        "primary_email_address_id": "idn_2",
        "email_addresses": [
            {"id": "idn_1", "email_address": f"old-{uid}@example.test"},
            {"id": "idn_2", "email_address": f"{uid}@example.test"},
        ],
    }
    body, headers = clerk("user.created", user)
    assert (await client.post(CLERK_URL, content=body, headers=headers)).json() == {
        "status": "processed"
    }
    body, headers = clerk("user.updated", {**user, "first_name": "Asha R."})
    assert (await client.post(CLERK_URL, content=body, headers=headers)).json() == {
        "status": "processed"
    }
    from app.models.user import User

    async with system_session(ws.sessions) as s:
        row = (
            await s.execute(select(User).where(User.email == f"{uid}@example.test"))
        ).scalar_one()
    assert row.full_name == "Asha R. Synthetic"


@pytest.mark.parametrize(
    ("event_type", "data"),
    [
        ("session.created", {"id": "sess_1"}),
        ("user.created", {"id": "u"}),
        ("organizationMembership.created", {}),
    ],
)
async def test_clerk_unhandled_or_incomplete_events_are_ignored(
    client: httpx.AsyncClient, queue: FakeTaskQueue, event_type: str, data: dict[str, Any]
) -> None:
    body, headers = clerk(event_type, data)
    assert (await client.post(CLERK_URL, content=body, headers=headers)).json() == {
        "status": "ignored"
    }


async def test_clerk_expired_and_invalid_signatures(
    client: httpx.AsyncClient, queue: FakeTaskQueue
) -> None:
    body, headers = clerk("user.created", {"id": "u"}, at=int(time.time()) - 3600)
    assert (await client.post(CLERK_URL, content=body, headers=headers)).status_code == 401
    body, headers = clerk("user.created", {"id": "u"})
    headers["svix-signature"] = "v1,AAAA"
    assert (await client.post(CLERK_URL, content=body, headers=headers)).status_code == 401

"""Contact support (#55): POST /support/requests stores the request, queues one internal email to
the support inbox through the outbox, audits it, limits each member to 10 an hour, and is isolated
per workspace."""

from __future__ import annotations

import uuid
from collections.abc import Sequence
from typing import Any

import httpx
import pytest
from fastapi import FastAPI
from sqlalchemy import text

from app.api import ratelimits
from app.api.deps import get_settings
from app.clients.mailer.fake import FakeSystemMailer
from app.clients.mailer.sender import SupportEmailSender
from app.clients.messaging.factory import build_action_senders
from app.clients.messaging.fake import FakeMessagingSender
from app.clients.ratelimit.fake import MemoryRateLimiter
from app.core.config import Settings
from app.core.constants import ActorType, AppEnv, Role
from app.core.record_constants import SUPPORT_EMAIL_KIND
from app.core.tenancy import TenantContext
from app.db.session import tenant_session
from app.repositories.support_request import SupportRequestRepository
from app.services.outbox_dispatcher import OutboxDispatcher
from tests.integration.conftest import Workspace

pytestmark = pytest.mark.asyncio

URL = "/api/v1/support/requests"
BODY: dict[str, Any] = {
    "kind": "error_report",
    "message": "Invoice PDF fails",
    "error_reference": "req_01J9ZKABC:7.x-y",
    "page": "/payments/invoices/INV-1",
}


def _ctx(ws: Workspace) -> TenantContext:
    return TenantContext(tenant_id=ws.tenant_id, actor_type=ActorType.SYSTEM)


async def _rows(ws: Workspace, sql: str, **params: Any) -> Sequence[Any]:
    async with tenant_session(_ctx(ws), ws.sessions) as s:
        return (await s.execute(text(sql), params)).all()


async def _post(
    client: httpx.AsyncClient, ws: Workspace, body: dict[str, Any] | None = None, **headers: str
) -> httpx.Response:
    return await client.post(URL, json=body or BODY, headers={**ws.headers(), **headers})


async def test_a_valid_request_is_stored_with_a_reference_and_one_outbox_item(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    r = await _post(client, ws, **{"User-Agent": "Mozilla/5.0 test"})
    assert r.status_code == 201, r.text
    created = r.json()
    assert set(created) == {"id", "kind", "created_at", "reference"}
    assert created["kind"] == "error_report"
    assert len(created["reference"]) == 12
    assert created["reference"].startswith("SUP-")
    [row] = await _rows(
        ws,
        "SELECT reference, kind, message, error_reference, page, user_agent, created_by"
        " FROM support_requests",
    )
    assert row[:6] == (
        created["reference"],
        "error_report",
        "Invoice PDF fails",
        "req_01J9ZKABC:7.x-y",
        "/payments/invoices/INV-1",
        "Mozilla/5.0 test",
    )
    assert row[6] == ws.owner_id
    [item] = await _rows(
        ws,
        "SELECT kind, idempotency_key, status, subject_type, subject_id FROM outbox",
    )
    assert item[0] == SUPPORT_EMAIL_KIND
    assert item[1] == f"support-request:{created['id']}"
    assert item[2] == "pending"
    assert (item[3], str(item[4])) == ("support_request", created["id"])


async def test_the_user_agent_is_truncated_and_optional_fields_may_be_left_out(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    r = await _post(
        client, ws, {"kind": "question", "message": "How?"}, **{"User-Agent": "x" * 500}
    )
    assert r.status_code == 201, r.text
    [row] = await _rows(
        ws, "SELECT length(user_agent), error_reference, page FROM support_requests"
    )
    assert tuple(row) == (300, None, None)


async def test_the_email_carries_what_was_typed_and_the_ids_and_nothing_else(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    secret = await client.post(
        "/api/v1/parties",
        json={"legal_name": "Secret Buyer GmbH", "roles": ["customer"], "country": "DE"},
        headers=ws.headers(),
    )
    assert secret.status_code == 201, secret.text
    r = await _post(client, ws)
    assert r.status_code == 201, r.text
    [(payload,)] = await _rows(
        ws, "SELECT payload FROM outbox WHERE kind = :k", k=SUPPORT_EMAIL_KIND
    )
    assert set(payload) == {"subject", "body_text", "summary"}  # no recipient in the payload
    [(tenant_name,)] = await _rows(ws, "SELECT name FROM tenants WHERE id = :t", t=ws.tenant_id)
    [(email,)] = await _rows(ws, "SELECT email FROM users WHERE id = :u", u=ws.owner_id)
    body = payload["body_text"]
    for expected in (
        tenant_name,
        str(ws.tenant_id),
        email,
        str(ws.owner_id),
        "/payments/invoices/INV-1",
        "req_01J9ZKABC:7.x-y",
        "Invoice PDF fails",
        r.json()["reference"],
    ):
        assert expected in body
    assert r.json()["reference"] in payload["subject"]
    assert "Secret Buyer" not in body + payload["subject"]
    assert "\n" not in payload["subject"]


async def test_any_signed_in_member_may_send_even_a_viewer(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    viewer = await ws.add_member(Role.VIEWER)
    r = await client.post(URL, json=BODY, headers=viewer)
    assert r.status_code == 201, r.text


async def test_sending_needs_a_signed_in_member(client: httpx.AsyncClient) -> None:
    r = await client.post(URL, json=BODY)
    assert r.status_code == 401


@pytest.mark.parametrize(
    "patch",
    [
        {"message": ""},
        {"message": "   "},
        {"message": "x" * 2001},
        {"error_reference": "has space"},
        {"error_reference": "bad/slash"},
        {"error_reference": "x" * 101},
        {"error_reference": ""},
        {"kind": "complaint"},
        {"page": "https://evil.example/x"},
        {"page": "//evil.example/x"},
        {"page": "/" + "a" * 300},
        {"unknown": 1},
    ],
)
async def test_invalid_input_is_a_422_and_stores_nothing(
    client: httpx.AsyncClient, ws: Workspace, patch: dict[str, Any]
) -> None:
    r = await _post(client, ws, {**BODY, **patch})
    assert r.status_code == 422, r.text
    assert await _rows(ws, "SELECT 1 FROM support_requests") == []
    assert await _rows(ws, "SELECT 1 FROM outbox WHERE kind = :k", k=SUPPORT_EMAIL_KIND) == []


async def test_the_message_at_the_limit_is_accepted(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    r = await _post(client, ws, {**BODY, "message": "x" * 2000, "error_reference": "e" * 100})
    assert r.status_code == 201, r.text


async def test_an_eleventh_request_in_an_hour_is_a_429_for_that_member_only(
    app: FastAPI, client: httpx.AsyncClient, ws: Workspace, monkeypatch: pytest.MonkeyPatch
) -> None:
    real = get_settings()
    monkeypatch.setattr(
        ratelimits, "get_settings", lambda: real.model_copy(update={"http_rate_limits": True})
    )
    limiter = MemoryRateLimiter()
    app.dependency_overrides[ratelimits.get_request_rate_limiter] = lambda: limiter
    for _ in range(10):
        assert (await _post(client, ws)).status_code == 201
    r = await _post(client, ws)
    assert r.status_code == 429, r.text
    assert int(r.headers["Retry-After"]) >= 1
    assert len(await _rows(ws, "SELECT 1 FROM support_requests")) == 10
    other_member = await ws.add_member(Role.SALES)
    assert (await client.post(URL, json=BODY, headers=other_member)).status_code == 201


async def test_the_request_is_audited_and_logged_as_an_event(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    created = (await _post(client, ws)).json()
    [audit] = await _rows(
        ws,
        "SELECT action, actor_id, summary FROM audit_log"
        " WHERE subject_type = 'support_request' AND subject_id = :id",
        id=uuid.UUID(created["id"]),
    )
    assert audit[0] == "create"
    assert audit[1] == ws.owner_id
    assert created["reference"] in audit[2]
    [event] = await _rows(
        ws,
        "SELECT type FROM domain_events WHERE subject_type = 'support_request'"
        " AND subject_id = :id",
        id=uuid.UUID(created["id"]),
    )
    assert event[0] == "support_request.created"


async def test_another_workspace_cannot_read_the_row(
    client: httpx.AsyncClient, ws: Workspace, other_ws: Workspace
) -> None:
    created = (await _post(client, ws)).json()
    async with tenant_session(_ctx(other_ws), other_ws.sessions) as s:
        repo = SupportRequestRepository(s)
        assert await repo.get(uuid.UUID(created["id"])) is None
        assert await repo.list() == []
    async with tenant_session(_ctx(ws), ws.sessions) as s:
        assert (await SupportRequestRepository(s).get(uuid.UUID(created["id"]))) is not None


async def _dispatch(ws: Workspace, actions: dict[str, Any]) -> Any:
    dispatcher = OutboxDispatcher.on_sessions(
        ws.sessions, FakeMessagingSender(), MemoryRateLimiter(), actions=actions
    )
    return await dispatcher.dispatch_tenant(ws.tenant_id)


async def test_with_a_mailer_the_dispatcher_sends_it_to_the_support_inbox_only(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    created = (await _post(client, ws)).json()
    mailer = FakeSystemMailer()
    inbox = get_settings().support_inbox_address
    report = await _dispatch(ws, {SUPPORT_EMAIL_KIND: SupportEmailSender(mailer, inbox)})
    assert report.claimed == 1
    [(key, email)] = mailer.sent.items()
    assert key == f"support-request:{created['id']}"
    assert email.to == inbox
    assert created["reference"] in email.subject
    [(status,)] = await _rows(ws, "SELECT status FROM outbox WHERE kind = :k", k=SUPPORT_EMAIL_KIND)
    assert status == "sent"


async def test_without_a_mailer_the_request_still_succeeds_and_the_item_fails_visibly(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    """MAILER_PROVIDER=none: no sender is wired. The row and the outbox item exist; the dispatcher
    resolves the item as `no_handler` (failed, visible), never a silent drop."""
    r = await _post(client, ws)
    assert r.status_code == 201, r.text
    assert len(await _rows(ws, "SELECT 1 FROM support_requests")) == 1
    senders = build_action_senders(
        Settings(_env_file=None, app_env=AppEnv.TEST, mailer_provider="none")  # type: ignore[call-arg]
    )
    assert SUPPORT_EMAIL_KIND not in senders
    await _dispatch(ws, dict(senders))
    [(status, error)] = await _rows(
        ws, "SELECT status, last_error FROM outbox WHERE kind = :k", k=SUPPORT_EMAIL_KIND
    )
    assert (status, error) == ("failed", "no_handler")

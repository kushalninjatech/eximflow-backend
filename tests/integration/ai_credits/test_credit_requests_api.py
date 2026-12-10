"""Asking for more AI credits (#710): one open request, an email to the support inbox, audit and
event; blank reason, not on credits and tenant isolation."""

from __future__ import annotations

import uuid
from collections.abc import Sequence
from decimal import Decimal
from typing import Any

import httpx
import pytest
from sqlalchemy import text

from app.core.ai_usage import Meter
from app.core.constants import Role
from app.core.record_constants import SUPPORT_EMAIL_KIND
from app.db.session import tenant_session
from tests.integration.ai_credits.support import grant, sys_ctx
from tests.integration.ai_usage.support import new_key, record
from tests.integration.conftest import Workspace

pytestmark = pytest.mark.asyncio

D = Decimal
URL = "/api/v1/billing/credits/requests"
REASON = "Importing last year's invoices this week"


async def _rows(ws: Workspace, sql: str, **params: Any) -> Sequence[Any]:
    async with tenant_session(sys_ctx(ws), ws.sessions) as s:
        return (await s.execute(text(sql), params)).all()


async def _post(
    client: httpx.AsyncClient,
    ws: Workspace,
    reason: Any = REASON,
    headers: dict[str, str] | None = None,
) -> httpx.Response:
    return await client.post(URL, json={"reason": reason}, headers=headers or ws.headers())


async def test_request_creates_row_email_audit_event(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    await grant(ws, 100)
    await record(ws, Meter.AI_DRAFTS, 5, new_key(Meter.AI_DRAFTS), feature="form_drafts")
    r = await _post(client, ws, f"  {REASON}  ")
    assert r.status_code == 201, r.text
    body = r.json()
    assert body["status"] == "open"
    assert body["reason"] == REASON
    assert D(body["balance_at_request"]) == D(90)
    assert body["reference"] == "CR-" + body["id"].replace("-", "")[:8].upper()
    assert body["resolved_at"] is None
    assert body["granted_amount"] is None
    assert body["resolution_note"] is None
    [row] = await _rows(ws, "SELECT reference, status, created_by FROM ai_credit_requests")
    assert row[:2] == (body["reference"], "open")
    assert row[2] == ws.owner_id

    [mail] = await _rows(
        ws,
        "SELECT payload, idempotency_key, status, subject_type FROM outbox WHERE kind = :k",
        k=SUPPORT_EMAIL_KIND,
    )
    payload, key, _status, subject_type = mail
    assert key == f"credit-request:{body['id']}"
    assert subject_type == "ai_credit_request"
    assert body["reference"] in payload["subject"]
    text_body = payload["body_text"]
    for expected in (
        body["reference"],
        str(ws.tenant_id),
        str(ws.owner_id),
        REASON,
        "/ops/credits",
    ):
        assert expected in text_body
    assert "owner-" in text_body
    assert "@example.test" in text_body

    [audit] = await _rows(
        ws,
        "SELECT action FROM audit_log WHERE subject_type = 'ai_credit_request'",
    )
    assert audit[0] == "create"
    [event] = await _rows(
        ws,
        "SELECT payload FROM domain_events WHERE type = 'ai_credit_request.created'",
    )
    assert event[0]["reference"] == body["reference"]

    got = await client.get(f"{URL}/{body['id']}", headers=ws.headers())
    assert got.status_code == 200, got.text
    assert got.json() == body
    status = (await client.get("/api/v1/billing/credits/status", headers=ws.headers())).json()
    assert status["open_request"]["reference"] == body["reference"]
    assert status["open_request"]["status"] == "open"


async def test_second_open_request_409(client: httpx.AsyncClient, ws: Workspace) -> None:
    await grant(ws, 10)
    first = (await _post(client, ws)).json()
    r = await _post(client, ws, "Another one")
    assert r.status_code == 409, r.text
    problem = r.json()
    assert problem["details"]["code"] == "credit_request_open"
    assert problem["details"]["reference"] == first["reference"]
    assert len(await _rows(ws, "SELECT 1 FROM ai_credit_requests")) == 1
    assert len(await _rows(ws, "SELECT 1 FROM outbox WHERE kind = :k", k=SUPPORT_EMAIL_KIND)) == 1


async def test_not_metered_409(client: httpx.AsyncClient, ws: Workspace) -> None:
    r = await _post(client, ws)
    assert r.status_code == 409, r.text
    assert r.json()["details"]["code"] == "credits_not_enabled"
    assert await _rows(ws, "SELECT 1 FROM ai_credit_requests") == []


@pytest.mark.parametrize("reason", ["", "   \n\t ", "x" * 501, None, 5])
async def test_blank_reason_422(client: httpx.AsyncClient, ws: Workspace, reason: Any) -> None:
    await grant(ws, 10)
    r = await _post(client, ws, reason)
    assert r.status_code == 422, r.text
    assert await _rows(ws, "SELECT 1 FROM ai_credit_requests") == []


async def test_unknown_field_422(client: httpx.AsyncClient, ws: Workspace) -> None:
    await grant(ws, 10)
    r = await client.post(URL, json={"reason": REASON, "amount": 5}, headers=ws.headers())
    assert r.status_code == 422, r.text


async def test_viewer_can_request(client: httpx.AsyncClient, ws: Workspace) -> None:
    await grant(ws, 10)
    viewer = await ws.add_member(Role.VIEWER)
    r = await _post(client, ws, headers=viewer)
    assert r.status_code == 201, r.text
    got = await client.get(f"{URL}/{r.json()['id']}", headers=viewer)
    assert got.status_code == 200, got.text


async def test_other_workspace_request_404(
    client: httpx.AsyncClient, ws: Workspace, other_ws: Workspace
) -> None:
    await grant(ws, 10)
    await grant(other_ws, 10)
    mine = (await _post(client, ws)).json()
    r = await client.get(f"{URL}/{mine['id']}", headers=other_ws.headers())
    assert r.status_code == 404, r.text
    assert r.json()["details"]["code"] == "credit_request_not_found"
    missing = await client.get(f"{URL}/{uuid.uuid4()}", headers=ws.headers())
    assert missing.status_code == 404
    # The other workspace is not blocked by A's open request.
    assert (await _post(client, other_ws)).status_code == 201
    status = (await client.get("/api/v1/billing/credits/status", headers=other_ws.headers())).json()
    assert status["open_request"]["id"] != mine["id"]


async def test_concurrent_request_race_409(
    client: httpx.AsyncClient, ws: Workspace, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The open-request pre-check misses (a concurrent request committed in between): the
    partial unique index answers, the savepoint rolls back and the request still ends in a 409
    with the open request's reference."""
    from app.repositories.ai_credit_reads import AICreditReadRepository

    await grant(ws, 10)
    first = (await _post(client, ws)).json()
    real = AICreditReadRepository.open_request
    calls = 0

    async def miss_once(self: AICreditReadRepository) -> Any:
        nonlocal calls
        calls += 1
        return None if calls == 1 else await real(self)

    monkeypatch.setattr(AICreditReadRepository, "open_request", miss_once)
    r = await _post(client, ws, "Racing request")
    assert r.status_code == 409, r.text
    assert r.json()["details"]["code"] == "credit_request_open"
    assert r.json()["details"]["reference"] == first["reference"]
    assert calls == 2  # the missed pre-check, then the lookup after the unique violation
    assert len(await _rows(ws, "SELECT 1 FROM ai_credit_requests")) == 1
    assert len(await _rows(ws, "SELECT 1 FROM outbox WHERE kind = :k", k=SUPPORT_EMAIL_KIND)) == 1

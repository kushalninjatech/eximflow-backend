"""Archive and restore Purser conversations (BM-198): owner only, idempotent, audited, and not an
AI action (works with Purser off); asking in an archived conversation is refused."""

from __future__ import annotations

import uuid

import httpx
from sqlalchemy import select

from app.core.ai_usage import AllowanceBehaviour, Meter
from app.core.constants import Role
from app.db.session import tenant_session
from app.models.audit import AuditLog, DomainEvent
from tests.integration.ai_usage.support import set_allowance
from tests.integration.conftest import Workspace
from tests.integration.purser.conftest import ask, system_ctx
from tests.purser_support import PurserRouter, say

BASE = "/api/v1/purser/conversations"


async def _create(client: httpx.AsyncClient, headers: dict[str, str]) -> str:
    r = await client.post(BASE, json={"title": "Cut-offs this week"}, headers=headers)
    assert r.status_code == 201, r.text
    return str(r.json()["id"])


async def _ids(client: httpx.AsyncClient, headers: dict[str, str], query: str = "") -> list[str]:
    r = await client.get(f"{BASE}{query}", headers=headers)
    assert r.status_code == 200, r.text
    return [c["id"] for c in r.json()["items"]]


async def _trail(ws: Workspace, name: str) -> tuple[list[AuditLog], list[DomainEvent]]:
    async with tenant_session(system_ctx(ws), ws.sessions) as s:
        audits = list((await s.execute(select(AuditLog).where(AuditLog.action == name))).scalars())
        events = list(
            (await s.execute(select(DomainEvent).where(DomainEvent.type == name))).scalars()
        )
    return audits, events


async def test_ac1_archive_hides(client: httpx.AsyncClient, ws: Workspace) -> None:
    h = ws.headers()
    cid = await _create(client, h)
    keep = await _create(client, h)
    r = await client.post(f"{BASE}/{cid}/archive", headers=h)
    assert r.status_code == 200, r.text
    assert r.json()["id"] == cid
    assert r.json()["status"] == "archived"
    assert r.json()["title"] == "Cut-offs this week"
    assert await _ids(client, h) == [keep]
    assert await _ids(client, h, "?include_archived=false") == [keep]
    assert set(await _ids(client, h, "?include_archived=true")) == {cid, keep}
    audits, events = await _trail(ws, "purser.conversation_archived")
    assert [str(a.subject_id) for a in audits] == [cid]
    assert [str(e.subject_id) for e in events] == [cid]


async def test_ac2_restore_idempotent(client: httpx.AsyncClient, ws: Workspace) -> None:
    h = ws.headers()
    cid = await _create(client, h)
    first = await client.post(f"{BASE}/{cid}/archive", headers=h)
    again = await client.post(f"{BASE}/{cid}/archive", headers=h)
    assert again.status_code == 200
    assert again.json() == first.json()
    audits, events = await _trail(ws, "purser.conversation_archived")
    assert len(audits) == 1
    assert len(events) == 1

    r = await client.post(f"{BASE}/{cid}/restore", headers=h)
    assert r.status_code == 200
    assert r.json()["status"] == "active"
    assert cid in await _ids(client, h)
    again = await client.post(f"{BASE}/{cid}/restore", headers=h)
    assert again.status_code == 200
    assert again.json() == r.json()
    audits, events = await _trail(ws, "purser.conversation_restored")
    assert len(audits) == 1
    assert len(events) == 1


async def test_ac3_not_owner_404(
    client: httpx.AsyncClient, ws: Workspace, other_ws: Workspace
) -> None:
    h = ws.headers()
    cid = await _create(client, h)
    colleague = await ws.add_member(Role.ADMIN)
    for who in (colleague, other_ws.headers()):
        for verb in ("archive", "restore"):
            r = await client.post(f"{BASE}/{cid}/{verb}", headers=who)
            assert r.status_code == 404, (verb, r.text)
    r = await client.post(f"{BASE}/{uuid.uuid4()}/archive", headers=h)
    assert r.status_code == 404
    assert (await client.get(f"{BASE}/{cid}", headers=h)).json()["status"] == "active"


async def test_ac4_ask_archived_409(
    client: httpx.AsyncClient, ws: Workspace, pr: PurserRouter
) -> None:
    pr.script(say("Nothing is on hold today."), say("Still nothing."))
    h = ws.headers()
    cid, _ = await ask(client, ws, "Which shipments are on hold?")
    r = await client.post(f"{BASE}/{cid}/archive", headers=h)
    assert r.status_code == 200
    r = await client.post(f"{BASE}/{cid}/messages", json={"content": "And now?"}, headers=h)
    assert r.status_code == 409
    assert r.json()["details"]["code"] == "conversation_archived"
    detail = (await client.get(f"{BASE}/{cid}", headers=h)).json()
    assert detail["message_count"] == 2
    assert len(detail["messages"]) == 2

    r = await client.post(f"{BASE}/{cid}/restore", headers=h)
    assert r.status_code == 200
    r = await client.post(f"{BASE}/{cid}/messages", json={"content": "And now?"}, headers=h)
    assert r.status_code == 200, r.text


async def test_ac5_purser_off(client: httpx.AsyncClient, ws: Workspace, pr: PurserRouter) -> None:
    pr.script(say("Nothing is on hold today."))
    h = ws.headers()
    cid, _ = await ask(client, ws, "Which shipments are on hold?")
    await set_allowance(ws, Meter.ASSISTANT_QUESTIONS, 1, AllowanceBehaviour.PAUSE)
    off = await client.post(f"{BASE}/{cid}/messages", json={"content": "x"}, headers=h)
    assert off.status_code == 409
    assert off.json()["details"]["code"] == "ai_feature_disabled"

    r = await client.post(f"{BASE}/{cid}/archive", headers=h)
    assert r.status_code == 200
    assert r.json()["status"] == "archived"
    assert cid in await _ids(client, h, "?include_archived=true")
    assert cid not in await _ids(client, h)
    r = await client.post(f"{BASE}/{cid}/restore", headers=h)
    assert r.status_code == 200
    assert r.json()["status"] == "active"
    assert cid in await _ids(client, h)

"""Getting-started checklist on GET /onboarding and its per-member dismissal (#37, ONB-08)."""

from __future__ import annotations

import uuid
from typing import Any

import httpx
import pytest
from fastapi import FastAPI
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine

from app.api.deps import get_current_user
from app.clients.messaging.fake import FakeMessagingSender
from app.clients.ratelimit.fake import MemoryRateLimiter
from app.core.constants import Role
from app.schemas.auth import CurrentUser
from app.services.outbox_dispatcher import OutboxDispatcher
from tests.integration.access.conftest import API, Directory, add_member
from tests.integration.access.test_invitations_members import email, invite
from tests.integration.compose.support import GENERATED, generate, world
from tests.integration.conftest import Workspace
from tests.integration.orders_support import create_quotation, line, master

ONB = f"{API}/onboarding"
DISMISS = f"{ONB}/checklist/dismiss"
RESTORE = f"{ONB}/checklist/restore"
KEYS = ["first_quote", "first_shipment", "first_document", "invite_team"]

pytestmark = pytest.mark.asyncio


async def checklist_of(client: httpx.AsyncClient, headers: dict[str, str]) -> dict[str, Any]:
    r = await client.get(ONB, headers=headers)
    assert r.status_code == 200, r.text
    data: dict[str, Any] = r.json()["checklist"]
    return data


def done_keys(c: dict[str, Any]) -> set[str]:
    return {i["key"] for i in c["items"] if i["done"]}


async def make_quotation(client: httpx.AsyncClient, ws: Workspace) -> None:
    m = await master(client, ws)
    await create_quotation(client, ws, m.customer, [line(m.acetone)])


async def make_issued_document(client: httpx.AsyncClient, ws: Workspace) -> None:
    w = await world(client, ws)
    gen = await generate(client, ws, "PL", shipment_id=w.shipment["id"])
    r = await client.post(
        f"{API}/approvals/{gen['approval_id']}/approve", json={}, headers=ws.headers()
    )
    assert r.status_code == 200, r.text
    await OutboxDispatcher.on_sessions(
        ws.sessions, FakeMessagingSender(), MemoryRateLimiter()
    ).dispatch_tenant(ws.tenant_id)
    issued = await client.get(f"{GENERATED}/{gen['id']}", headers=ws.headers())
    assert issued.json()["issued_at"] is not None


async def test_ac1_fresh_workspace(client: httpx.AsyncClient, ws: Workspace) -> None:
    c = await checklist_of(client, ws.headers())
    assert [i["key"] for i in c["items"]] == KEYS
    assert [i["screen"] for i in c["items"]] == ["QUO-02", "SHP-01", "DOC-01", "SET-06"]
    assert not any(i["done"] for i in c["items"])
    assert (c["done"], c["total"], c["dismissed"]) == (0, 4, False)
    assert all(i["label"] for i in c["items"])


@pytest.mark.parametrize("key", KEYS)
async def test_ac2_items_done(client: httpx.AsyncClient, ws: Workspace, key: str) -> None:
    if key == "first_quote":
        await make_quotation(client, ws)
    elif key == "first_shipment":
        await world(client, ws)
    elif key == "first_document":
        await make_issued_document(client, ws)
    else:
        await add_member(client, ws, Role.SALES)
    c = await checklist_of(client, ws.headers())
    assert key in done_keys(c)
    if key in {"first_quote", "invite_team"}:
        assert done_keys(c) == {key}
    assert c["done"] == len(done_keys(c))


async def test_ac2_pending_invitation_marks_invite_team_done(
    client: httpx.AsyncClient, ws: Workspace, directory: Directory
) -> None:
    assert "invite_team" not in done_keys(await checklist_of(client, ws.headers()))
    r = await invite(client, ws, email())
    assert r.status_code == 201, r.text
    c = await checklist_of(client, ws.headers())
    assert done_keys(c) == {"invite_team"}


async def test_ac2_generated_but_not_finalised_document_is_not_done(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    w = await world(client, ws)
    await generate(client, ws, "PL", shipment_id=w.shipment["id"])
    assert "first_document" not in done_keys(await checklist_of(client, ws.headers()))


async def test_ac2_all_four_done(client: httpx.AsyncClient, ws: Workspace) -> None:
    await make_quotation(client, ws)
    await make_issued_document(client, ws)  # also creates a shipment
    await add_member(client, ws, Role.SALES)
    c = await checklist_of(client, ws.headers())
    assert done_keys(c) == set(KEYS)
    assert (c["done"], c["total"]) == (4, 4)


async def test_ac3_dismiss_is_per_member(client: httpx.AsyncClient, ws: Workspace) -> None:
    other = await add_member(client, ws, Role.SALES)
    r = await client.post(DISMISS, headers=ws.headers())
    assert r.status_code == 200, r.text
    assert r.json()["checklist"]["dismissed"] is True
    assert "steps" in r.json()
    assert (await checklist_of(client, ws.headers()))["dismissed"] is True
    assert (await checklist_of(client, other.headers))["dismissed"] is False
    r = await client.post(RESTORE, headers=ws.headers())
    assert r.status_code == 200
    assert r.json()["checklist"]["dismissed"] is False
    assert (await checklist_of(client, ws.headers()))["dismissed"] is False


async def audit_rows(owner_engine: AsyncEngine, ws: Workspace) -> list[str]:
    async with owner_engine.begin() as conn:
        await conn.execute(
            text("SELECT set_config('app.tenant_id', :t, true)"), {"t": str(ws.tenant_id)}
        )
        rows = await conn.execute(
            text(
                "SELECT summary FROM audit_log WHERE subject_type = 'membership' "
                "AND summary LIKE 'Getting-started%' ORDER BY created_at"
            )
        )
        return [r[0] for r in rows]


async def dismissed_at(owner_engine: AsyncEngine, ws: Workspace) -> Any:
    async with owner_engine.begin() as conn:
        await conn.execute(
            text("SELECT set_config('app.tenant_id', :t, true)"), {"t": str(ws.tenant_id)}
        )
        row = await conn.execute(
            text(
                "SELECT getting_started_dismissed_at FROM memberships WHERE tenant_id = :t "
                "AND getting_started_dismissed_at IS NOT NULL"
            ),
            {"t": ws.tenant_id},
        )
        return [r[0] for r in row]


async def test_ac4_audit_and_idempotent(
    client: httpx.AsyncClient, ws: Workspace, owner_engine: AsyncEngine
) -> None:
    h = ws.headers()
    assert (await client.post(DISMISS, headers=h)).status_code == 200
    first = await dismissed_at(owner_engine, ws)
    assert len(first) == 1
    assert (await client.post(DISMISS, headers=h)).status_code == 200
    assert await dismissed_at(owner_engine, ws) == first  # timestamp unchanged
    assert await audit_rows(owner_engine, ws) == ["Getting-started checklist dismissed"]
    assert (await client.post(RESTORE, headers=h)).status_code == 200
    assert (await client.post(RESTORE, headers=h)).status_code == 200  # idempotent too
    assert await dismissed_at(owner_engine, ws) == []
    assert await audit_rows(owner_engine, ws) == [
        "Getting-started checklist dismissed",
        "Getting-started checklist restored",
    ]


async def test_ac5_tenant_isolation(
    client: httpx.AsyncClient, ws: Workspace, other_ws: Workspace
) -> None:
    await make_quotation(client, other_ws)
    await make_issued_document(client, other_ws)
    await add_member(client, other_ws, Role.SALES)
    assert done_keys(await checklist_of(client, other_ws.headers())) == set(KEYS)
    mine = await checklist_of(client, ws.headers())
    assert done_keys(mine) == set()
    assert mine["done"] == 0
    # Dismissing in the other workspace never touches this one.
    assert (await client.post(DISMISS, headers=other_ws.headers())).status_code == 200
    assert (await checklist_of(client, ws.headers()))["dismissed"] is False


async def test_ac6_permissions(client: httpx.AsyncClient, ws: Workspace, app: FastAPI) -> None:
    # No fixed or custom role can lack tenant:read (it is always granted), so the refusal is
    # proven with a caller whose permissions were stripped at the dependency.
    current = (await client.get(f"{API}/me", headers=ws.headers())).json()
    stripped = CurrentUser(
        user_id=uuid.UUID(current["user_id"]),
        tenant_id=ws.tenant_id,
        membership_id=uuid.uuid4(),
        role=Role.VIEWER,
        email="viewer@example.test",
        permissions=frozenset(),
    )
    app.dependency_overrides[get_current_user] = lambda: stripped
    try:
        assert (await client.get(ONB)).status_code == 403
        assert (await client.post(DISMISS)).status_code == 403
        assert (await client.post(RESTORE)).status_code == 403
    finally:
        del app.dependency_overrides[get_current_user]
    for url in (DISMISS, RESTORE):
        assert (await client.post(url)).status_code == 401
    # Every fixed role holds tenant:read, so any of them may dismiss for themselves.
    viewer = await add_member(client, ws, Role.VIEWER)
    assert (await client.post(DISMISS, headers=viewer.headers)).status_code == 200
    # The migration's own round trip (upgrade, downgrade, one head) runs in test_migrations.py.

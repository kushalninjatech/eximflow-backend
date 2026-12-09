"""#655 AC1-AC3, AC6: `purser_roles` / `purser_custom_role_ids` on `GET/PUT /ai/settings`."""

from __future__ import annotations

import uuid
from typing import Any

import httpx
from sqlalchemy import select

from app.core.constants import ActorType, Role
from app.core.tenancy import TenantContext
from app.db.session import tenant_session
from app.models.audit import AuditLog, DomainEvent
from tests.integration.autonomy.test_ai_settings_api import BODY, URL
from tests.integration.conftest import Workspace
from tests.integration.platform_access.support import create_role


async def put(
    client: httpx.AsyncClient, ws: Workspace, extra: dict[str, Any], headers: Any = None
) -> httpx.Response:
    h = headers or ws.headers()
    cur = await client.get(URL, headers=ws.headers())
    return await client.put(
        URL, json={**BODY, **extra}, headers={**h, "If-Match": cur.headers["etag"]}
    )


async def test_get_defaults_include_purser_fields(client: httpx.AsyncClient, ws: Workspace) -> None:
    body = (await client.get(URL, headers=ws.headers())).json()
    assert body["purser_roles"] is None
    assert body["purser_custom_role_ids"] == []


async def test_put_saves_roles_with_owner_added(client: httpx.AsyncClient, ws: Workspace) -> None:
    r = await put(client, ws, {"purser_roles": ["sales", "ops", "sales"]})
    assert r.status_code == 200, r.text
    assert r.json()["purser_roles"] == ["owner", "sales", "operations"]
    assert r.json()["version"] == 2
    ctx = TenantContext(tenant_id=ws.tenant_id, actor_type=ActorType.SYSTEM)
    async with tenant_session(ctx, ws.sessions) as s:
        audits = list(
            (
                await s.execute(
                    select(AuditLog).where(AuditLog.subject_type == "ai_workspace_settings")
                )
            ).scalars()
        )
        events = list(
            (
                await s.execute(
                    select(DomainEvent).where(DomainEvent.type == "ai_settings.updated")
                )
            ).scalars()
        )
    assert len(audits) == 1
    assert audits[0].changes["purser_roles"] == {
        "from": None,
        "to": ["owner", "sales", "operations"],
    }
    assert len(events) == 1
    assert "purser_roles" in events[0].payload["changed"]


async def test_omitted_fields_unchanged(client: httpx.AsyncClient, ws: Workspace) -> None:
    role = await create_role(client, ws)
    first = await put(
        client, ws, {"purser_roles": ["sales"], "purser_custom_role_ids": [role["id"]]}
    )
    assert first.status_code == 200, first.text
    again = await put(client, ws, {"digest": "daily"})
    assert again.status_code == 200, again.text
    assert again.json()["purser_roles"] == ["owner", "sales"]
    assert again.json()["purser_custom_role_ids"] == [role["id"]]


async def test_explicit_null_means_every_member(client: httpx.AsyncClient, ws: Workspace) -> None:
    await put(client, ws, {"purser_roles": ["sales"]})
    r = await put(client, ws, {"purser_roles": None})
    assert r.status_code == 200, r.text
    assert r.json()["purser_roles"] is None
    empty = await put(client, ws, {"purser_roles": []})
    assert empty.json()["purser_roles"] == ["owner"]


async def test_unknown_archived_or_foreign_custom_role_422(
    client: httpx.AsyncClient, ws: Workspace, other_ws: Workspace
) -> None:
    mine = await create_role(client, ws)
    archived = await create_role(client, ws)
    gone = await client.delete(f"/api/v1/roles/{archived['id']}", headers=ws.headers())
    assert gone.status_code == 200, gone.text
    foreign = await create_role(client, other_ws)
    unknown = str(uuid.uuid4())
    bad = [unknown, archived["id"], foreign["id"]]
    before = (await client.get(URL, headers=ws.headers())).json()
    r = await put(client, ws, {"purser_custom_role_ids": [mine["id"], *bad]})
    assert r.status_code == 422, r.text
    assert r.json()["details"]["code"] == "custom_role_not_found"
    assert r.json()["details"]["ids"] == bad
    assert (await client.get(URL, headers=ws.headers())).json() == before


async def test_only_settings_manage_may_change_roles(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    for role in (Role.VIEWER, Role.SALES, Role.FINANCE):
        h = await ws.add_member(role)
        r = await put(client, ws, {"purser_roles": ["sales"]}, headers=h)
        assert r.status_code == 403, (role, r.text)
    assert (await client.get(URL, headers=ws.headers())).json()["purser_roles"] is None

"""Tenant isolation for master-list entries (ADR 0255)."""

from __future__ import annotations

import httpx
from sqlalchemy import text

from app.core.constants import ActorType
from app.core.tenancy import TenantContext
from app.db.session import tenant_session
from tests.integration.conftest import Workspace
from tests.integration.masters.support import ok, with_etag
from tests.integration.test_master_lists_api import UNIT, URL


async def test_ac6_other_workspace_cannot_see_or_change_entries(
    client: httpx.AsyncClient, ws: Workspace, other_ws: Workspace
) -> None:
    entry = await ok(await client.post(f"{URL}/units", json=UNIT, headers=ws.headers()), 201)
    url = f"{URL}/units/{entry['id']}"
    theirs = other_ws.headers()
    assert (await ok(await client.get(f"{URL}/units", headers=theirs)))["items"] == []
    patched = await client.patch(url, json={"name": "x"}, headers=with_etag(theirs, 1))
    assert patched.status_code == 404
    assert (await client.delete(url, headers=with_etag(theirs, 1))).status_code == 404
    assert (await client.post(f"{url}/restore", headers=theirs)).status_code == 404
    # The same code is free in the other workspace.
    await ok(await client.post(f"{URL}/units", json=UNIT, headers=theirs), 201)
    mine = await ok(await client.get(f"{URL}/units", headers=ws.headers()))
    assert [r["id"] for r in mine["items"]] == [entry["id"]]


async def test_ac6_direct_sql_is_tenant_scoped(
    client: httpx.AsyncClient, ws: Workspace, other_ws: Workspace
) -> None:
    await ok(await client.post(f"{URL}/units", json=UNIT, headers=ws.headers()), 201)
    ctx = TenantContext(tenant_id=other_ws.tenant_id, actor_type=ActorType.SYSTEM)
    async with tenant_session(ctx, other_ws.sessions) as s:
        count = (await s.execute(text("SELECT count(*) FROM master_list_entries"))).scalar_one()
        deleted = (await s.execute(text("DELETE FROM master_list_entries RETURNING id"))).all()
    assert count == 0
    assert deleted == []

"""`GET /me` tells the app which plan the workspace is on (#707): `plan_code` and `early_access`,
the same for every member (no new permission)."""

from __future__ import annotations

import httpx

from app.core.constants import Role
from tests.integration.billing.support import cycle
from tests.integration.conftest import Workspace

ME = "/api/v1/me"


async def test_me_shows_early_access(client: httpx.AsyncClient, ws: Workspace) -> None:
    await cycle(ws)
    r = await client.get(ME, headers=ws.headers())
    assert r.status_code == 200, r.text
    me = r.json()
    assert me["plan_code"] == "early_access"
    assert me["early_access"] is True
    assert me["tenant"]["id"] == str(ws.tenant_id)


async def test_me_without_subscription(client: httpx.AsyncClient, ws: Workspace) -> None:
    r = await client.get(ME, headers=ws.headers())
    assert r.status_code == 200, r.text
    me = r.json()
    assert me["plan_code"] is None
    assert me["early_access"] is False


async def test_viewer_sees_plan(client: httpx.AsyncClient, ws: Workspace) -> None:
    await cycle(ws)
    viewer = await ws.add_member(Role.VIEWER)
    as_viewer = await client.get(ME, headers=viewer)
    as_owner = await client.get(ME, headers=ws.headers())
    assert as_viewer.status_code == 200, as_viewer.text
    assert as_viewer.json()["role"] == "viewer"
    for field in ("plan_code", "early_access"):
        assert as_viewer.json()[field] == as_owner.json()[field]
    assert (as_viewer.json()["plan_code"], as_viewer.json()["early_access"]) == (
        "early_access",
        True,
    )

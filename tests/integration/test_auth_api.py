"""Token → tenant/user/role resolution, end to end through the API."""

from __future__ import annotations

import httpx
import pytest
from sqlalchemy import text

from app.clients.auth.base import Principal
from app.core.constants import Role
from app.core.exceptions import PermissionDeniedError, UnauthorizedError
from app.core.permissions import Permission, permissions_for
from app.services.auth_service import AuthService
from tests.integration.conftest import Workspace

ME = "/api/v1/me"


async def test_no_token_is_401(client: httpx.AsyncClient) -> None:
    r = await client.get(ME)
    assert r.status_code == 401
    assert r.headers["content-type"] == "application/problem+json"
    assert r.json()["type"].endswith("/unauthenticated")


@pytest.mark.parametrize("token", ["garbage", "fake:only-two", "fake::x", "Bearer"])
async def test_malformed_token_is_401(client: httpx.AsyncClient, token: str) -> None:
    r = await client.get(ME, headers={"Authorization": f"Bearer {token}"})
    assert r.status_code == 401


async def test_unknown_subject_is_401(client: httpx.AsyncClient, ws: Workspace) -> None:
    r = await client.get(ME, headers=ws.headers("user_nobody"))
    assert r.status_code == 401
    assert r.json()["detail"] == "This account isn't set up yet."


async def test_unknown_org_is_403(client: httpx.AsyncClient, ws: Workspace) -> None:
    r = await client.get(
        ME, headers={"Authorization": f"Bearer fake:org_unknown:{ws.owner_subject}"}
    )
    assert r.status_code == 403
    assert r.json()["detail"] == "This workspace isn't set up yet."


async def test_member_of_another_workspace_is_403(
    client: httpx.AsyncClient, ws: Workspace, other_ws: Workspace
) -> None:
    # A real user of workspace A presenting workspace B's org id.
    r = await client.get(
        ME, headers={"Authorization": f"Bearer fake:{other_ws.org}:{ws.owner_subject}"}
    )
    assert r.status_code == 403
    assert r.json()["detail"] == "You don't have access to this workspace."


async def test_me_returns_role_permissions_and_workspace(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    r = await client.get(ME, headers=ws.headers())
    assert r.status_code == 200
    body = r.json()
    assert body["role"] == "owner"
    assert body["tenant"]["id"] == str(ws.tenant_id)
    assert body["tenant"]["fiscal_year_start_month"] == 4
    assert set(body["permissions"]) == {p.value for p in Permission}


@pytest.mark.parametrize("role", [Role.ADMIN, Role.OPS, Role.FINANCE, Role.VIEWER])
async def test_each_role_gets_its_permissions(
    client: httpx.AsyncClient, ws: Workspace, role: Role
) -> None:
    headers = await ws.add_member(role)
    body = (await client.get(ME, headers=headers)).json()
    assert body["role"] == role.value
    assert set(body["permissions"]) == {p.value for p in permissions_for(role)}


async def test_disabled_member_is_403(client: httpx.AsyncClient, ws: Workspace) -> None:
    headers = await ws.add_member(Role.OPS)
    members = (await client.get("/api/v1/workspace/members", headers=ws.headers())).json()
    # Stored as `operations` (ADR 0077); `Role.OPS` is an alias of it.
    ops = next(m for m in members if m["role"] == Role.OPERATIONS.value)
    r = await client.patch(
        f"/api/v1/workspace/members/{ops['membership_id']}",
        json={"status": "disabled"},
        headers=ws.headers(),
    )
    assert r.status_code == 200
    assert (await client.get(ME, headers=headers)).status_code == 403


async def test_suspended_workspace_is_403(
    client: httpx.AsyncClient, ws: Workspace, owner_engine: object
) -> None:
    async with ws.sessions() as s, s.begin():
        await s.execute(
            text("UPDATE tenants SET status = 'suspended' WHERE id = :id"), {"id": ws.tenant_id}
        )
    r = await client.get(ME, headers=ws.headers())
    assert r.status_code == 403
    assert r.json()["detail"] == "This workspace is suspended."


async def test_token_without_org_asks_to_choose_a_workspace(ws: Workspace) -> None:
    service = AuthService(ws.sessions)
    with pytest.raises(PermissionDeniedError, match="Choose a workspace"):
        await service.resolve(
            Principal(provider="fake", subject=ws.owner_subject, org_external_id=None)
        )


async def test_identity_from_another_provider_does_not_match(ws: Workspace) -> None:
    service = AuthService(ws.sessions)
    with pytest.raises(UnauthorizedError):
        await service.resolve(
            Principal(provider="clerk", subject=ws.owner_subject, org_external_id=ws.org)
        )

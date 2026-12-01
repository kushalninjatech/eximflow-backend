"""Workspace "require two-factor sign-in" (SET-15, ADR 0119 §3): set by owners/admins, enforced on
every request from the session's claims (fake tokens: `:mfa` = second factor verified)."""

from __future__ import annotations

import httpx
import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine

from app.core.constants import Role
from tests.integration.access.conftest import API, add_member
from tests.integration.conftest import Workspace

SEC = f"{API}/workspace/security"

pytestmark = pytest.mark.asyncio


def mfa(headers: dict[str, str]) -> dict[str, str]:
    return {"Authorization": headers["Authorization"] + ":mfa"}


async def require_2fa(client: httpx.AsyncClient, ws: Workspace, on: bool = True) -> None:
    r = await client.put(SEC, json={"require_two_factor": on}, headers=mfa(ws.headers()))
    assert r.status_code == 200, r.text
    assert r.json()["require_two_factor"] is on


async def test_policy_is_off_by_default_and_shows_the_session(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    r = await client.get(SEC, headers=ws.headers())
    assert r.status_code == 200
    body = r.json()
    assert body["require_two_factor"] is False
    assert body["session_two_factor"] is False
    assert "single sign-on" in body["sso"].lower()
    r = await client.get(SEC, headers=mfa(ws.headers()))
    assert r.json()["session_two_factor"] is True
    assert (await client.get(f"{API}/workspace", headers=ws.headers())).json()[
        "require_two_factor"
    ] is False


async def test_turning_it_on_needs_your_own_second_factor(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    r = await client.put(SEC, json={"require_two_factor": True}, headers=ws.headers())
    assert r.status_code == 409
    assert r.json()["details"]["code"] == "two_factor_enable_first"
    assert (await client.get(SEC, headers=ws.headers())).json()["require_two_factor"] is False


async def test_every_request_needs_a_second_factor_once_required(
    client: httpx.AsyncClient, ws: Workspace, other_ws: Workspace
) -> None:
    ops = await add_member(client, ws, Role.OPERATIONS)
    await require_2fa(client, ws)
    for headers in (ws.headers(), ops.headers):
        r = await client.get(f"{API}/parties", headers=headers)
        assert r.status_code == 403
        assert r.headers["content-type"] == "application/problem+json"
        assert r.json()["details"] == {"code": "two_factor_required"}
        assert "two-factor" in r.json()["detail"]
        assert (await client.get(f"{API}/me", headers=headers)).status_code == 403
        assert (await client.get(f"{API}/parties", headers=mfa(headers))).status_code == 200
    # Another workspace's policy is its own.
    assert (await client.get(f"{API}/parties", headers=other_ws.headers())).status_code == 200
    # Turned off again: plain sessions work.
    await require_2fa(client, ws, on=False)
    assert (await client.get(f"{API}/parties", headers=ops.headers)).status_code == 200


async def test_non_members_learn_nothing_about_the_policy(
    client: httpx.AsyncClient, ws: Workspace, other_ws: Workspace
) -> None:
    await require_2fa(client, ws)
    stranger = {"Authorization": f"Bearer fake:{ws.org}:{other_ws.owner_subject}"}
    r = await client.get(f"{API}/parties", headers=stranger)
    assert r.status_code == 403
    assert (r.json().get("details") or {}).get("code") != "two_factor_required"


@pytest.mark.parametrize("role", [Role.OPERATIONS, Role.FINANCE, Role.VIEWER])
async def test_only_owners_and_admins_change_it(
    client: httpx.AsyncClient, ws: Workspace, role: Role
) -> None:
    member = await add_member(client, ws, role)
    assert (await client.get(SEC, headers=member.headers)).status_code == 200
    r = await client.put(SEC, json={"require_two_factor": True}, headers=mfa(member.headers))
    assert r.status_code == 403


async def test_admins_change_it_and_changes_are_audited(
    client: httpx.AsyncClient, ws: Workspace, owner_engine: AsyncEngine
) -> None:
    admin = await add_member(client, ws, Role.ADMIN)
    r = await client.put(SEC, json={"require_two_factor": True}, headers=mfa(admin.headers))
    assert r.status_code == 200
    # The same value again is not a change.
    r = await client.put(SEC, json={"require_two_factor": True}, headers=mfa(admin.headers))
    assert r.status_code == 200
    async with owner_engine.connect() as conn:
        await conn.execute(
            text("SELECT set_config('app.tenant_id', :t, true)"), {"t": str(ws.tenant_id)}
        )
        changes = (
            (
                await conn.execute(
                    text("SELECT changes FROM audit_log WHERE summary = 'Sign-in security changed'")
                )
            )
            .scalars()
            .all()
        )
        events = (
            await conn.execute(
                text("SELECT count(*) FROM domain_events WHERE type = 'workspace.security_updated'")
            )
        ).scalar_one()
    assert changes == [{"require_two_factor": {"from": False, "to": True}}]
    assert events == 1


async def test_unknown_fields_are_422(client: httpx.AsyncClient, ws: Workspace) -> None:
    r = await client.put(
        SEC, json={"require_two_factor": True, "sso": "on"}, headers=mfa(ws.headers())
    )
    assert r.status_code == 422

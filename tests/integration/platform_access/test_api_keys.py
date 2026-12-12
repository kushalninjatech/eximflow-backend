"""Workspace API keys end to end (SET-19, ADR 0146): shown once and hashed at rest; scopes per
resource and read/write; public operations only; revoked, expired and rotated keys; IP
allow-lists; per-key rate limits; the audit of key use; and a key from one workspace never
reaching another."""

from __future__ import annotations

import hashlib
import uuid
from datetime import timedelta
from typing import Any

import httpx
import pytest
from fastapi import FastAPI
from sqlalchemy import text, update

from app.api import deps
from app.api.deps import base as deps_base  # #799: patch where the provider reads it
from app.api.ratelimits import get_request_rate_limiter
from app.clients.ratelimit.fake import MemoryRateLimiter
from app.core import clock
from app.core.constants import ActorType, Role
from app.core.tenancy import TenantContext
from app.db.session import tenant_session
from app.models.platform_access import ApiKey
from tests.integration.conftest import Workspace
from tests.integration.platform_access.support import (
    API,
    KEYS,
    bearer,
    create_key,
    customer,
    member_id,
    new_shipment,
    ok,
    problem,
    shipment_body,
)

SHIPMENTS = f"{API}/shipments"


def _ctx(ws: Workspace) -> TenantContext:
    return TenantContext(tenant_id=ws.tenant_id, actor_type=ActorType.SYSTEM)


async def _expire(ws: Workspace, key_id: str) -> None:
    async with tenant_session(_ctx(ws), ws.sessions) as s:
        await s.execute(
            update(ApiKey)
            .where(ApiKey.id == uuid.UUID(key_id))
            .values(expires_at=clock.now() - timedelta(seconds=1))
        )


async def _outcomes(client: httpx.AsyncClient, ws: Workspace, key_id: str) -> list[str]:
    log = await ok(await client.get(f"{KEYS}/{key_id}/requests", headers=ws.headers()))
    return [r["outcome"] for r in log["items"]]


async def test_the_token_is_shown_once_and_only_its_hash_is_kept(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    created = await create_key(client, ws, ["shipments:read"])
    token = created["token"]
    assert token.startswith(f"{created['hint']}.")
    assert created["state"] == "active"
    assert created["member"]["id"] == await member_id(client, ws, ws.headers())
    got = await ok(await client.get(f"{KEYS}/{created['id']}", headers=ws.headers()))
    assert "token" not in got
    listed = await ok(await client.get(KEYS, headers=ws.headers()))
    assert token not in str(listed)
    async with tenant_session(_ctx(ws), ws.sessions) as s:
        row = (
            (await s.execute(text("SELECT * FROM api_keys WHERE id = :id"), {"id": created["id"]}))
            .mappings()
            .one()
        )
    assert row["secret_hash"] == hashlib.sha256(token.encode()).hexdigest()
    assert token not in str(dict(row))
    history = await ok(
        await client.get(
            f"{API}/audit",
            params={"subject_type": "api_key", "subject_id": created["id"]},
            headers=ws.headers(),
        )
    )
    assert token not in str(history)
    assert created["hint"] in str(history)


async def test_a_read_only_shipments_key_lists_shipments_and_is_refused_everything_else(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    shipment = await new_shipment(client, ws)
    key = await create_key(client, ws, ["shipments:read"])
    auth = bearer(key["token"])
    listed = await ok(await client.get(SHIPMENTS, headers=auth))
    assert shipment["id"] in {s["id"] for s in listed["items"]}
    assert (await client.get(f"{SHIPMENTS}/{shipment['id']}", headers=auth)).status_code == 200
    body = shipment_body(await customer(client, ws))
    problem(await client.post(SHIPMENTS, json=body, headers=auth), 403, "api_key_scope_missing")
    problem(await client.get(f"{API}/parties", headers=auth), 403, "api_key_scope_missing")
    problem(await client.get(KEYS, headers=auth), 403, "api_key_route_not_public")
    problem(
        await client.post(KEYS, json={"name": "x", "scopes": ["shipments:read"]}, headers=auth),
        403,
        "api_key_route_not_public",
    )
    problem(await client.get(f"{API}/approvals", headers=auth), 403, "api_key_route_not_public")
    outcomes = await _outcomes(client, ws, key["id"])
    assert outcomes.count("allowed") == 2
    assert {"scope_missing", "route_not_public"} <= set(outcomes)
    got = await ok(await client.get(f"{KEYS}/{key['id']}", headers=ws.headers()))
    assert got["last_used_at"] is not None
    assert got["last_used_ip"]


async def test_a_write_key_acts_for_its_member(client: httpx.AsyncClient, ws: Workspace) -> None:
    key = await create_key(client, ws, ["shipments:write", "parties:read"])
    created = await ok(
        await client.post(
            SHIPMENTS, json=shipment_body(await customer(client, ws)), headers=bearer(key["token"])
        ),
        201,
    )
    history = await ok(
        await client.get(
            f"{API}/audit",
            params={"subject_type": "shipment", "subject_id": created["id"]},
            headers=ws.headers(),
        )
    )
    assert history["items"][-1]["actor_id"] == str(ws.owner_id)


async def test_a_key_never_does_more_than_its_member(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    viewer = await ws.add_member(Role.VIEWER)
    key = await create_key(
        client, ws, ["shipments:write"], member_id=await member_id(client, ws, viewer)
    )
    body = shipment_body(await customer(client, ws))
    r = await client.post(SHIPMENTS, json=body, headers=bearer(key["token"]))
    assert r.status_code == 403
    # Nobody makes a key that acts as someone who can do more than they can.
    admin = await ws.add_member(Role.ADMIN)
    finance = await member_id(client, ws, await ws.add_member(Role.FINANCE))
    r = await client.post(
        KEYS,
        json={"name": "Treasury", "scopes": ["payments:read"], "member_id": finance},
        headers=admin,
    )
    problem(r, 403, "role_wider_than_you")


async def test_revoked_expired_and_unknown_keys_are_refused(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    key = await create_key(client, ws, ["shipments:read"])
    auth = bearer(key["token"])
    assert (await client.get(SHIPMENTS, headers=auth)).status_code == 200
    revoked = await ok(await client.post(f"{KEYS}/{key['id']}/revoke", headers=ws.headers()))
    assert revoked["state"] == "revoked"
    problem(await client.get(SHIPMENTS, headers=auth), 401)
    again = await ok(await client.post(f"{KEYS}/{key['id']}/revoke", headers=ws.headers()))
    assert again["revoked_at"] == revoked["revoked_at"]
    expiring = await create_key(client, ws, ["shipments:read"])
    await _expire(ws, expiring["id"])
    problem(await client.get(SHIPMENTS, headers=bearer(expiring["token"])), 401)
    got = await ok(await client.get(f"{KEYS}/{expiring['id']}", headers=ws.headers()))
    assert got["state"] == "expired"
    forged = expiring["token"][:-4] + "AAAA"
    problem(await client.get(SHIPMENTS, headers=bearer(forged)), 401)
    problem(await client.get(SHIPMENTS, headers=bearer("efk_" + "a" * 16 + "." + "B" * 43)), 401)
    past = (clock.now() - timedelta(days=1)).isoformat()
    r = await client.post(
        KEYS,
        json={"name": "old", "scopes": ["shipments:read"], "expires_at": past},
        headers=ws.headers(),
    )
    problem(r, 422, "expiry_past")


async def test_rotation_keeps_the_old_key_for_the_overlap_only(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    old = await create_key(client, ws, ["shipments:read"], ip_allowlist=["127.0.0.1"])
    new = await ok(
        await client.post(
            f"{KEYS}/{old['id']}/rotate", json={"overlap_hours": 1}, headers=ws.headers()
        ),
        201,
    )
    assert new["token"] != old["token"]
    assert new["rotated_from_id"] == old["id"]
    assert new["scopes"] == old["scopes"]
    assert new["ip_allowlist"] == ["127.0.0.1/32"]
    assert (await client.get(SHIPMENTS, headers=bearer(old["token"]))).status_code == 200
    assert (await client.get(SHIPMENTS, headers=bearer(new["token"]))).status_code == 200
    rotating = await ok(await client.get(f"{KEYS}/{old['id']}", headers=ws.headers()))
    assert rotating["state"] == "rotating"
    assert rotating["expires_at"] is not None
    # Rotating the new one with no overlap stops it at once.
    newest = await ok(
        await client.post(
            f"{KEYS}/{new['id']}/rotate", json={"overlap_hours": 0}, headers=ws.headers()
        ),
        201,
    )
    problem(await client.get(SHIPMENTS, headers=bearer(new["token"])), 401)
    assert (await client.get(SHIPMENTS, headers=bearer(newest["token"]))).status_code == 200
    await _expire(ws, old["id"])
    problem(await client.get(SHIPMENTS, headers=bearer(old["token"])), 401)
    problem(
        await client.post(f"{KEYS}/{old['id']}/rotate", json={}, headers=ws.headers()),
        409,
        "api_key_revoked",
    )


async def test_ip_allow_list(client: httpx.AsyncClient, ws: Workspace) -> None:
    key = await create_key(client, ws, ["shipments:read"], ip_allowlist=["203.0.113.0/24"])
    problem(await client.get(SHIPMENTS, headers=bearer(key["token"])), 403, "api_key_ip_denied")
    assert "ip_denied" in await _outcomes(client, ws, key["id"])
    r = await client.patch(
        f"{KEYS}/{key['id']}",
        json={"ip_allowlist": ["127.0.0.1", "203.0.113.0/24"]},
        headers={**ws.headers(), "If-Match": f'W/"{key["version"]}"'},
    )
    assert (await ok(r))["ip_allowlist"] == ["127.0.0.1/32", "203.0.113.0/24"]
    assert (await client.get(SHIPMENTS, headers=bearer(key["token"]))).status_code == 200
    r = await client.patch(
        f"{KEYS}/{key['id']}",
        json={"ip_allowlist": ["not-an-ip"]},
        headers={**ws.headers(), "If-Match": 'W/"2"'},
    )
    problem(r, 422, "invalid_ip")


@pytest.fixture
def limited_app(app: FastAPI, monkeypatch: pytest.MonkeyPatch) -> FastAPI:
    real = deps.get_settings()
    monkeypatch.setattr(
        deps_base, "get_settings", lambda: real.model_copy(update={"http_rate_limits": True})
    )
    limiter = MemoryRateLimiter()
    app.dependency_overrides[get_request_rate_limiter] = lambda: limiter
    return app


async def test_each_key_has_its_own_rate_limit(
    limited_app: FastAPI, client: httpx.AsyncClient, ws: Workspace
) -> None:
    key = await create_key(client, ws, ["shipments:read"], rate_limit_per_minute=2)
    other = await create_key(client, ws, ["shipments:read"])
    auth = bearer(key["token"])
    assert (await client.get(SHIPMENTS, headers=auth)).status_code == 200
    assert (await client.get(SHIPMENTS, headers=auth)).status_code == 200
    limited = await client.get(SHIPMENTS, headers=auth)
    problem(limited, 429, "api_key_rate_limited")
    assert int(limited.headers["Retry-After"]) >= 1
    assert (await client.get(SHIPMENTS, headers=bearer(other["token"]))).status_code == 200
    assert "rate_limited" in await _outcomes(client, ws, key["id"])
    got = await ok(await client.get(f"{KEYS}/{other['id']}", headers=ws.headers()))
    assert got["rate_limit_per_minute"] == deps.get_settings().api_key_requests_per_minute


async def test_a_key_from_one_workspace_never_reads_another(
    client: httpx.AsyncClient, ws: Workspace, other_ws: Workspace
) -> None:
    theirs = await new_shipment(client, other_ws)
    mine = await new_shipment(client, ws)
    key = await create_key(client, ws, ["shipments:read"])
    auth = bearer(key["token"])
    listed = await ok(await client.get(SHIPMENTS, headers=auth))
    ids = {s["id"] for s in listed["items"]}
    assert mine["id"] in ids
    assert theirs["id"] not in ids
    problem(await client.get(f"{SHIPMENTS}/{theirs['id']}", headers=auth), 404)
    # Keys and their logs are invisible across workspaces.
    problem(await client.get(f"{KEYS}/{key['id']}", headers=other_ws.headers()), 404)
    assert key["id"] not in str(await ok(await client.get(KEYS, headers=other_ws.headers())))
    problem(await client.post(f"{KEYS}/{key['id']}/revoke", headers=other_ws.headers()), 404)
    assert (await client.get(SHIPMENTS, headers=auth)).status_code == 200


async def test_removing_a_member_revokes_their_keys(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    ops = await ws.add_member(Role.OPERATIONS)
    ops_member = await member_id(client, ws, ops)
    key = await create_key(client, ws, ["shipments:read"], member_id=ops_member)
    assert (await client.get(SHIPMENTS, headers=bearer(key["token"]))).status_code == 200
    removed = await client.delete(f"{API}/workspace/members/{ops_member}", headers=ws.headers())
    assert removed.status_code == 204, removed.text
    problem(await client.get(SHIPMENTS, headers=bearer(key["token"])), 401)
    got = await ok(await client.get(f"{KEYS}/{key['id']}", headers=ws.headers()))
    assert got["state"] == "revoked"
    problem(
        await client.post(
            KEYS,
            json={"name": "gone", "scopes": ["shipments:read"], "member_id": ops_member},
            headers=ws.headers(),
        ),
        422,
        "member_inactive",
    )


async def test_only_integration_managers_manage_keys(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    sales = await ws.add_member(Role.SALES)
    assert (await client.get(KEYS, headers=sales)).status_code == 403
    r = await client.post(KEYS, json={"name": "x", "scopes": ["shipments:read"]}, headers=sales)
    assert r.status_code == 403
    scopes: list[dict[str, Any]] = await ok(await client.get(f"{API}/api-scopes", headers=sales))
    shipments = next(s for s in scopes if s["key"] == "shipments:read")
    assert "list_shipments" in shipments["operations"]

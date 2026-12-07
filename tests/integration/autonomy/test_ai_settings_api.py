"""AC1-AC5 (#34, ADR 0210 §5.2-5.3): `GET/PUT /ai/settings` read and save a workspace's AI limits."""

from __future__ import annotations

import uuid
from typing import Any

import httpx
from sqlalchemy import func, select

from app.core.constants import ActorType, Role
from app.core.tenancy import TenantContext
from app.db.session import tenant_session
from app.models.ai_workspace_settings import AIWorkspaceSettings
from app.models.audit import AuditLog, DomainEvent
from tests.integration.conftest import Workspace

URL = "/api/v1/ai/settings"
BODY: dict[str, Any] = {
    "daily_auto_cap": 40,
    "anomaly_hold": True,
    "digest": "weekly",
    "desk_case_budget_usd": "8.00",
}


async def counts(ws: Workspace) -> tuple[int, int, int]:
    """(settings rows, audit rows, events) for this workspace's AI settings."""
    ctx = TenantContext(tenant_id=ws.tenant_id, actor_type=ActorType.SYSTEM)
    async with tenant_session(ctx, ws.sessions) as s:
        rows = (await s.execute(select(func.count()).select_from(AIWorkspaceSettings))).scalar_one()
        audits = (
            await s.execute(
                select(func.count())
                .select_from(AuditLog)
                .where(AuditLog.subject_type == "ai_workspace_settings")
            )
        ).scalar_one()
        events = (
            await s.execute(
                select(func.count())
                .select_from(DomainEvent)
                .where(DomainEvent.type == "ai_settings.updated")
            )
        ).scalar_one()
    return int(rows), int(audits), int(events)


async def test_ac1_get_returns_defaults_and_creates_row_once(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    member = await ws.add_member(Role.VIEWER)
    r = await client.get(URL, headers=member)
    assert r.status_code == 200, r.text
    body = r.json()
    assert r.headers["etag"] == 'W/"1"'
    assert {k: body[k] for k in ("daily_auto_cap", "anomaly_hold", "digest")} == {
        "daily_auto_cap": 100,
        "anomaly_hold": True,
        "digest": "daily",
    }
    assert body["desk_case_budget_usd"] == "5.0000"
    assert body["version"] == 1
    assert body["updated_by"] is None
    assert body["updated_at"]
    again = await client.get(URL, headers=ws.headers())
    assert again.json()["version"] == 1
    assert await counts(ws) == (1, 0, 0)


async def test_ac2_put_saves_audits_and_emits_event(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    first = await client.get(URL, headers=ws.headers())
    r = await client.put(
        URL, json=BODY, headers={**ws.headers(), "If-Match": first.headers["etag"]}
    )
    assert r.status_code == 200, r.text
    body = r.json()
    assert r.headers["etag"] == 'W/"2"'
    assert body["version"] == 2
    assert body["desk_case_budget_usd"] == "8.0000"
    assert body["daily_auto_cap"] == 40
    assert body["digest"] == "weekly"
    assert body["updated_by"] == str(ws.owner_id)
    assert (await client.get(URL, headers=ws.headers())).json() == body

    ctx = TenantContext(tenant_id=ws.tenant_id, actor_type=ActorType.SYSTEM)
    async with tenant_session(ctx, ws.sessions) as s:
        audit = (
            (
                await s.execute(
                    select(AuditLog).where(AuditLog.subject_type == "ai_workspace_settings")
                )
            )
            .scalars()
            .all()
        )
        events = (
            (await s.execute(select(DomainEvent).where(DomainEvent.type == "ai_settings.updated")))
            .scalars()
            .all()
        )
    assert len(audit) == 1
    assert len(events) == 1
    assert audit[0].changes == {
        "daily_auto_cap": {"from": 100, "to": 40},
        "digest": {"from": "daily", "to": "weekly"},
        "desk_case_budget_usd": {"from": "5.0000", "to": "8.0000"},
    }
    assert audit[0].summary == "AI limits changed"
    assert events[0].payload == {
        "version": 2,
        "changed": ["daily_auto_cap", "desk_case_budget_usd", "digest"],
    }
    assert events[0].subject_id == audit[0].subject_id


async def test_first_put_without_prior_get(client: httpx.AsyncClient, ws: Workspace) -> None:
    r = await client.put(URL, json=BODY, headers={**ws.headers(), "If-Match": 'W/"1"'})
    assert r.status_code == 200, r.text
    assert r.json()["version"] == 2


async def test_ac3_if_match_required_and_stale(client: httpx.AsyncClient, ws: Workspace) -> None:
    await client.get(URL, headers=ws.headers())
    no_header = await client.put(URL, json=BODY, headers=ws.headers())
    assert no_header.status_code == 428
    malformed = await client.put(URL, json=BODY, headers={**ws.headers(), "If-Match": "nope"})
    assert malformed.status_code == 412
    ok = await client.put(URL, json=BODY, headers={**ws.headers(), "If-Match": 'W/"1"'})
    assert ok.status_code == 200
    stale = await client.put(
        URL, json={**BODY, "daily_auto_cap": 7}, headers={**ws.headers(), "If-Match": 'W/"1"'}
    )
    assert stale.status_code == 412
    assert stale.json()["details"]["current_version"] == 2
    now = (await client.get(URL, headers=ws.headers())).json()
    assert now["daily_auto_cap"] == 40
    assert now["version"] == 2
    bad = await client.put(
        URL, json={**BODY, "daily_auto_cap": 1001}, headers={**ws.headers(), "If-Match": 'W/"2"'}
    )
    assert bad.status_code == 422
    assert bad.json()["errors"][0]["loc"] == ["body", "daily_auto_cap"]


async def test_ac4_only_settings_manage_may_change(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    await client.get(URL, headers=ws.headers())
    for role in (Role.VIEWER, Role.SALES, Role.FINANCE):
        member = await ws.add_member(role)
        assert (await client.get(URL, headers=member)).status_code == 200
        put = await client.put(URL, json=BODY, headers={**member, "If-Match": 'W/"1"'})
        assert put.status_code == 403, role
    admin = await ws.add_member(Role.ADMIN)
    ok = await client.put(URL, json=BODY, headers={**admin, "If-Match": 'W/"1"'})
    assert ok.status_code == 200, ok.text


async def test_ac5_tenant_isolation(
    client: httpx.AsyncClient, ws: Workspace, other_ws: Workspace
) -> None:
    await client.get(URL, headers=ws.headers())
    saved = await client.put(
        URL, json={**BODY, "daily_auto_cap": 40}, headers={**ws.headers(), "If-Match": 'W/"1"'}
    )
    assert saved.status_code == 200
    theirs = await client.get(URL, headers=other_ws.headers())
    assert theirs.json()["daily_auto_cap"] == 100
    assert theirs.json()["version"] == 1
    r = await client.put(
        URL,
        json={**BODY, "daily_auto_cap": 55},
        headers={**other_ws.headers(), "If-Match": theirs.headers["etag"]},
    )
    assert r.status_code == 200
    mine = (await client.get(URL, headers=ws.headers())).json()
    assert mine["daily_auto_cap"] == 40
    assert mine["version"] == 2
    assert uuid.UUID(r.json()["updated_by"]) == other_ws.owner_id

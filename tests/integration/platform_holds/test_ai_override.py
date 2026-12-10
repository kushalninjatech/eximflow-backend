"""The platform AI override per workspace (#716, ADR 0706): an operator turns all AI, or chosen
AI features, off for one workspace above its own settings (reason `platform_override`). Members
get 409 `ai_feature_disabled`, manual work carries on, `mode none` restores the workspace's own
settings, every write is audited three ways, and an override on A never touches B."""

from __future__ import annotations

import asyncio
import uuid
from datetime import datetime
from pathlib import Path
from typing import Any

import httpx
import pytest
from alembic import command
from alembic.config import Config
from alembic.script import ScriptDirectory
from sqlalchemy import select, text
from sqlalchemy.exc import DBAPIError
from sqlalchemy.ext.asyncio import AsyncEngine

from app.core import clock
from app.core.ai_features import AIFeature, AIMode
from app.core.constants import TenantStatus
from app.core.platform_ops_constants import PLATFORM_TENANT_ID, OperatorRole
from app.db.session import system_session, tenant_session
from app.models.audit import AuditLog, DomainEvent
from app.models.ops_ai_override import OpsWorkspaceAIOverride
from app.models.platform_ops import OpsAudit
from app.services.ai_feature_service import AIFeatureGate
from tests.ai_switches import set_mode, turn_off
from tests.integration.ai_usage.support import sys_ctx
from tests.integration.conftest import PrivateStack, Workspace
from tests.integration.ops.conftest import PersonFactory
from tests.integration.platform_holds.ops_workspaces_support import code_of, detail_url, one

ROOT = Path(__file__).resolve().parents[3]
TABLE = "ops_workspace_ai_overrides"
API = "/api/v1"
PURSER = f"{API}/purser/conversations"
DRAFTS = f"{API}/ai/drafts"
FEATURES = f"{API}/ai/features"
PARTIES = f"{API}/parties"
DRAFT_BODY = {"kind": "contact", "source": {"text": "Anna Weber"}}
ACTIONS = ("workspace.ai_override_set", "workspace.ai_override_cleared")
REASON = "Cost spike under review"


def url(ws: Workspace | uuid.UUID) -> str:
    tenant = ws.tenant_id if isinstance(ws, Workspace) else ws
    return f"/ops/v1/workspaces/{tenant}/ai-override"


async def put(
    client: httpx.AsyncClient, ws: Workspace | uuid.UUID, headers: dict[str, str], **body: Any
) -> httpx.Response:
    return await client.put(url(ws), headers=headers, json=body)


async def operator(make_person: PersonFactory, staff_org: str) -> dict[str, str]:
    return (await make_person(OperatorRole.OPERATOR)).headers(staff_org)


def refused(r: httpx.Response, feature: str) -> dict[str, Any]:
    assert r.status_code == 409, r.text
    body: dict[str, Any] = r.json()
    assert body["details"] == {
        "code": "ai_feature_disabled",
        "feature": feature,
        "reason": "platform_override",
    }
    return body


def feature(body: dict[str, Any], key: str) -> dict[str, Any]:
    return next(f for f in body["features"] if f["key"] == key)


async def stored(ws: Workspace) -> OpsWorkspaceAIOverride | None:
    async with system_session(ws.sessions) as s:
        return await s.get(OpsWorkspaceAIOverride, ws.tenant_id)


async def ops_rows(ws: Workspace, since: datetime) -> list[OpsAudit]:
    async with system_session(ws.sessions) as s:
        stmt = (
            select(OpsAudit)
            .where(
                OpsAudit.action.in_(ACTIONS),
                OpsAudit.target_id == str(ws.tenant_id),
                OpsAudit.at >= since,
            )
            .order_by(OpsAudit.at, OpsAudit.id)
        )
        return list((await s.execute(stmt)).scalars())


async def tenant_trail(ws: Workspace) -> tuple[list[AuditLog], list[DomainEvent]]:
    async with tenant_session(sys_ctx(ws), ws.sessions) as s:
        audits = (
            await s.execute(
                select(AuditLog)
                .where(AuditLog.subject_type == "ai_override")
                .order_by(AuditLog.created_at, AuditLog.id)
            )
        ).scalars()
        events = (
            await s.execute(
                select(DomainEvent).where(DomainEvent.type == "workspace.ai_override_changed")
            )
        ).scalars()
        return list(audits), list(events)


# ---------------------------------------------------------------- AC2 effect


async def test_overridden_feature_409(
    client: httpx.AsyncClient, ws: Workspace, staff_org: str, make_person: PersonFactory
) -> None:
    h = await operator(make_person, staff_org)
    assert (await client.post(PURSER, json={}, headers=ws.headers())).status_code == 201
    r = await put(
        client, ws, h, mode="features_off", features=["voice_notes", "purser"], reason=REASON
    )
    got = await one(r)
    assert (got["mode"], got["features"], got["reason"]) == (
        "features_off",
        ["voice_notes", "purser"],
        REASON,
    )
    assert got["set_at"] is not None
    body = refused(await client.post(PURSER, json={}, headers=ws.headers()), "purser")
    assert "is turned off for this workspace by EximFlow." in body["detail"]
    assert body["detail"].endswith("Contact us to turn it back on.")
    # Workers and the model router's backstop see the same decision.
    gate = AIFeatureGate.on(ws.sessions)
    decision = await gate.decision(sys_ctx(ws), AIFeature.PURSER)
    assert (decision.enabled, decision.reason.value) == (False, "platform_override")

    # all_off: every AI endpoint refuses, shadow included.
    await set_mode(ws.sessions, ws.tenant_id, AIMode.SHADOW, AIFeature.SMART_INBOX)
    await one(await put(client, ws, h, mode="all_off", reason=REASON))
    refused(await client.post(DRAFTS, json=DRAFT_BODY, headers=ws.headers()), "form_drafts")
    inbox = await gate.decision(sys_ctx(ws), AIFeature.SMART_INBOX)
    assert (inbox.mode, inbox.reason.value) == (AIMode.OFF, "platform_override")


async def test_other_features_and_manual_work(
    client: httpx.AsyncClient, ws: Workspace, staff_org: str, make_person: PersonFactory
) -> None:
    h = await operator(make_person, staff_org)
    await one(await put(client, ws, h, mode="features_off", features=["purser"], reason=REASON))
    refused(await client.post(PURSER, json={}, headers=ws.headers()), "purser")
    # Another feature carries on.
    drafts = await client.post(DRAFTS, json=DRAFT_BODY, headers=ws.headers())
    assert drafts.status_code != 409, drafts.text
    # Manual paths keep working, with all AI off too.
    await one(await put(client, ws, h, mode="all_off", reason=REASON))
    party = {"legal_name": "Override Synthetic GmbH", "roles": ["customer"], "country": "DE"}
    assert (await client.post(PARTIES, json=party, headers=ws.headers())).status_code == 201
    assert (await client.get(PURSER, headers=ws.headers())).status_code == 200
    assert (await client.get(FEATURES, headers=ws.headers())).status_code == 200


async def test_features_overview_reason(
    client: httpx.AsyncClient, ws: Workspace, staff_org: str, make_person: PersonFactory
) -> None:
    h = await operator(make_person, staff_org)
    await one(await put(client, ws, h, mode="features_off", features=["purser"], reason=REASON))
    view = await one(await client.get(FEATURES, headers=ws.headers()))
    purser = feature(view, "purser")
    assert (purser["enabled"], purser["mode"], purser["reason"], purser["reason_label"]) == (
        False,
        "off",
        "platform_override",
        "Off: turned off by EximFlow",
    )
    assert purser["workspace_enabled"] is True
    assert feature(view, "form_drafts")["reason"] == "on"
    assert (view["enabled"], view["reason"]) == (True, "on")

    await one(await put(client, ws, h, mode="all_off", reason=REASON))
    view = await one(await client.get(FEATURES, headers=ws.headers()))
    assert (view["enabled"], view["mode"], view["reason"]) == (False, "off", "platform_override")
    assert view["reason_label"] == "Off: turned off by EximFlow"
    # Every feature the deployment allows reads the override; the deployment's own "off" wins.
    reasons = {f["key"]: f["reason"] for f in view["features"]}
    assert set(reasons.values()) <= {"platform_override", "feature_off_for_deployment"}
    assert reasons["purser"] == reasons["form_drafts"] == "platform_override"


# ---------------------------------------------------------------- AC3 set and clear


async def test_set_and_clear_audited(
    client: httpx.AsyncClient, ws: Workspace, staff_org: str, make_person: PersonFactory
) -> None:
    person = await make_person(OperatorRole.OPERATOR)
    h = person.headers(staff_org)
    since = clock.now()
    # The workspace's own choice: Draft with AI off. The override sits above it.
    await turn_off(ws.sessions, ws.tenant_id, AIFeature.FORM_DRAFTS)
    # `none` with no row: 200, nothing written.
    none = await one(await put(client, ws, h, mode="none"))
    assert none == {
        "mode": "none",
        "features": [],
        "reason": None,
        "set_at": None,
        "set_by_email": None,
    }
    assert await stored(ws) is None
    assert await ops_rows(ws, since) == []

    got = await one(
        await put(client, ws, h, mode="features_off", features=["purser", "purser"], reason=REASON)
    )
    assert got["features"] == ["purser"]
    assert got["set_by_email"] == person.email
    row = await stored(ws)
    assert row is not None
    assert (row.all_off, row.features_off, row.reason, row.set_by) == (
        False,
        ["purser"],
        REASON,
        person.user_id,
    )
    assert await one(await client.get(url(ws), headers=h)) == got
    # Replaced by all_off (still one row).
    got = await one(await put(client, ws, h, mode="all_off", reason="Investigating"))
    assert (got["mode"], got["features"], got["reason"]) == ("all_off", [], "Investigating")
    async with system_session(ws.sessions) as s:
        count = await s.scalar(
            text(f"SELECT count(*) FROM {TABLE} WHERE workspace_id = :w"), {"w": ws.tenant_id}
        )
    assert count == 1
    # Cleared: the row goes and the workspace's own settings come back.
    cleared = await one(await put(client, ws, h, mode="none", reason="Resolved"))
    assert cleared["mode"] == "none"
    assert await stored(ws) is None
    view = await one(await client.get(FEATURES, headers=ws.headers()))
    assert feature(view, "purser")["reason"] == "on"
    assert feature(view, "form_drafts")["reason"] == "feature_off_for_workspace"
    assert (await client.post(PURSER, json={}, headers=ws.headers())).status_code == 201

    rows = await ops_rows(ws, since)
    assert [a.action for a in rows] == [
        "workspace.ai_override_set",
        "workspace.ai_override_set",
        "workspace.ai_override_cleared",
    ]
    assert rows[0].actor_user_id == person.user_id
    assert rows[0].details["after"] == {"mode": "features_off", "features": ["purser"]}
    assert rows[0].details["reason"] == REASON
    assert rows[1].details["before"] == {"mode": "features_off", "features": ["purser"]}
    assert rows[2].details == {
        "before": {"mode": "all_off", "features": []},
        "after": {"mode": "none", "features": []},
        "reason": "Resolved",
    }
    audits, events = await tenant_trail(ws)
    assert [a.action for a in audits] == ["create", "update", "delete"]
    assert all(a.actor_type == "system" for a in audits)
    assert audits[0].summary
    assert "EximFlow" in audits[0].summary
    assert len(events) == 3
    assert sorted(e.payload["cleared"] for e in events) == [False, False, True]


async def test_first_override_set_twice_at_once(
    client: httpx.AsyncClient, ws: Workspace, staff_org: str, make_person: PersonFactory
) -> None:
    """Two operators set the first override at the same moment: no primary-key error, one row."""
    h = await operator(make_person, staff_org)
    results = await asyncio.gather(
        put(client, ws, h, mode="all_off", reason="First"),
        put(client, ws, h, mode="features_off", features=["purser"], reason="Second"),
    )
    assert [r.status_code for r in results] == [200, 200], [r.text for r in results]
    async with system_session(ws.sessions) as s:
        count = await s.scalar(
            text(f"SELECT count(*) FROM {TABLE} WHERE workspace_id = :w"), {"w": ws.tenant_id}
        )
    assert count == 1
    row = await stored(ws)
    assert row is not None
    assert row.reason in {"First", "Second"}


async def test_validation_422(
    client: httpx.AsyncClient, ws: Workspace, staff_org: str, make_person: PersonFactory
) -> None:
    h = await operator(make_person, staff_org)
    for body in (
        {"mode": "features_off", "features": ["nonsense"], "reason": REASON},  # unknown feature
        {"mode": "features_off", "features": [], "reason": REASON},  # empty list
        {"mode": "features_off", "reason": REASON},
        {"mode": "all_off"},  # missing reason
        {"mode": "all_off", "reason": "   "},  # blank reason
        {"mode": "features_off", "features": ["purser"]},
        {"mode": "all_off", "features": ["purser"], "reason": REASON},  # features only for f_o
        {"mode": "none", "features": ["purser"]},
        {"mode": "all_off", "reason": "x" * 501},
        {"mode": "off", "reason": REASON},
        {"mode": "all_off", "reason": REASON, "extra": 1},
    ):
        r = await put(client, ws, h, **body)
        assert r.status_code == 422, (body, r.text)
    assert await stored(ws) is None
    # Onboarding import is a feature and may be overridden; 500 characters is allowed.
    ok = await put(
        client, ws, h, mode="features_off", features=["onboarding_import"], reason="x" * 500
    )
    assert (await one(ok))["features"] == ["onboarding_import"]


# ---------------------------------------------------------------- AC4 detail


async def test_detail_includes_override(
    client: httpx.AsyncClient, ws: Workspace, staff_org: str, make_person: PersonFactory
) -> None:
    person = await make_person(OperatorRole.OPERATOR)
    h = person.headers(staff_org)
    detail = await one(await client.get(detail_url(ws), headers=h))
    assert detail["ai_override"] == {
        "mode": "none",
        "features": [],
        "reason": None,
        "set_at": None,
        "set_by_email": None,
    }
    await one(await put(client, ws, h, mode="features_off", features=["purser"], reason=REASON))
    detail = await one(await client.get(detail_url(ws), headers=h))
    assert detail["ai_override"]["mode"] == "features_off"
    assert detail["ai_override"]["features"] == ["purser"]
    assert detail["ai_override"]["reason"] == REASON
    assert detail["ai_override"]["set_by_email"] == person.email


# ---------------------------------------------------------------- AC5 isolation and 404


async def test_override_on_a_not_b(
    client: httpx.AsyncClient,
    ws: Workspace,
    other_ws: Workspace,
    staff_org: str,
    make_person: PersonFactory,
) -> None:
    h = await operator(make_person, staff_org)
    await one(await put(client, ws, h, mode="all_off", reason=REASON))
    refused(await client.post(PURSER, json={}, headers=ws.headers()), "purser")
    assert (await client.post(PURSER, json={}, headers=other_ws.headers())).status_code == 201
    view = await one(await client.get(FEATURES, headers=other_ws.headers()))
    assert (view["enabled"], view["reason"]) == (True, "on")
    gate = AIFeatureGate.on(other_ws.sessions)
    assert (await gate.decision(sys_ctx(other_ws), AIFeature.PURSER)).enabled
    assert (await one(await client.get(url(other_ws), headers=h)))["mode"] == "none"
    detail = await one(await client.get(detail_url(other_ws), headers=h))
    assert detail["ai_override"]["mode"] == "none"
    assert await stored(other_ws) is None


async def test_unknown_or_platform_404(
    client: httpx.AsyncClient, ws: Workspace, staff_org: str, make_person: PersonFactory
) -> None:
    h = await operator(make_person, staff_org)
    for tenant_id in (PLATFORM_TENANT_ID, uuid.uuid4()):
        code_of(await client.get(url(tenant_id), headers=h), 404, "workspace_not_found")
        r = await put(client, tenant_id, h, mode="all_off", reason=REASON)
        code_of(r, 404, "workspace_not_found")
    # A deleted workspace is never a target either.
    async with tenant_session(sys_ctx(ws), ws.sessions) as s:
        await s.execute(
            text("UPDATE tenants SET status = :d WHERE id = :t"),
            {"d": TenantStatus.DELETED.value, "t": ws.tenant_id},
        )
    code_of(await put(client, ws, h, mode="all_off", reason=REASON), 404, "workspace_not_found")
    assert await stored(ws) is None


# ---------------------------------------------------------------- AC6 permission


async def test_member_token_403(client: httpx.AsyncClient, ws: Workspace) -> None:
    for method in ("GET", "PUT"):
        r = await client.request(
            method, url(ws), headers=ws.headers(), json={"mode": "all_off", "reason": REASON}
        )
        code_of(r, 403, "operator_only")
    assert await stored(ws) is None


async def test_reviewer_cannot_set(
    client: httpx.AsyncClient, ws: Workspace, staff_org: str, make_person: PersonFactory
) -> None:
    h = (await make_person(OperatorRole.REVIEWER)).headers(staff_org)
    assert (await one(await client.get(url(ws), headers=h)))["mode"] == "none"
    code_of(await put(client, ws, h, mode="all_off", reason=REASON), 403, "operator_only")
    code_of(await put(client, ws, h, mode="none"), 403, "operator_only")
    assert await stored(ws) is None


# ---------------------------------------------------------------- AC7 migration


async def test_migration_0708(
    owner_engine: AsyncEngine, ws: Workspace, private_stack: PrivateStack
) -> None:
    async with owner_engine.connect() as conn:
        flags = (
            await conn.execute(
                text("SELECT relrowsecurity FROM pg_class WHERE relname = :t"), {"t": TABLE}
            )
        ).one()
        assert tuple(flags) == (False,)  # global: no RLS
        grants = set(
            (
                await conn.execute(
                    text(
                        "SELECT privilege_type FROM information_schema.role_table_grants"
                        " WHERE grantee = 'eximflow_app' AND table_name = :t"
                    ),
                    {"t": TABLE},
                )
            ).scalars()
        )
        assert grants == {"SELECT", "INSERT", "UPDATE", "DELETE"}
        checks = set(
            (
                await conn.execute(
                    text(
                        "SELECT conname FROM pg_constraint WHERE contype = 'c'"
                        f" AND conrelid = '{TABLE}'::regclass"
                    )
                )
            ).scalars()
        )
        assert checks == {"ck_ops_workspace_ai_overrides_something_off"}
    # The CHECK: something must be off; defaults are all_off false and an empty list.
    insert = f"INSERT INTO {TABLE} (workspace_id, reason, all_off, features_off)"
    async with tenant_session(sys_ctx(ws), ws.sessions) as s:
        with pytest.raises(DBAPIError) as refused_row:
            async with s.begin_nested():
                await s.execute(
                    text(f"INSERT INTO {TABLE} (workspace_id, reason) VALUES (:w, 'r')"),
                    {"w": ws.tenant_id},
                )
        assert "check constraint" in str(refused_row.value)
        await s.execute(
            text(f"{insert} VALUES (:w, 'r', false, ARRAY['purser'])"), {"w": ws.tenant_id}
        )
        with pytest.raises(DBAPIError) as twice:
            async with s.begin_nested():
                await s.execute(
                    text(f"{insert} VALUES (:w, 'r', true, '{{}}')"), {"w": ws.tenant_id}
                )
        assert "pk_ops_workspace_ai_overrides" in str(twice.value)
        # The app role clears by deleting.
        await s.execute(text(f"DELETE FROM {TABLE} WHERE workspace_id = :w"), {"w": ws.tenant_id})

    # Downgrade on a database of its own (a downgrade on the shared one would strand later tests).
    engine = private_stack.owner_engine
    cfg = Config(str(ROOT / "alembic.ini"))
    cfg.attributes["dsn"] = private_stack.settings.postgres_migrate_dsn

    async def exists() -> bool:
        async with engine.connect() as conn:
            return bool(await conn.scalar(text(f"SELECT to_regclass('{TABLE}') IS NOT NULL")))

    assert await exists()
    script = ScriptDirectory.from_config(cfg).get_revision("0708")
    assert script is not None
    below = script.down_revision
    assert isinstance(below, str)
    await asyncio.to_thread(command.downgrade, cfg, below)
    assert not await exists()

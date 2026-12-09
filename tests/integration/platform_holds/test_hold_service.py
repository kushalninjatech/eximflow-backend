"""`WorkspaceHoldService` (#714, ADR 0704): hold and release write one tenant audit row and one
event each (never the internal reason), refuse a second hold, the wrong release, and the platform
or an unknown workspace; and migration 0707 adds and drops the hold columns."""

from __future__ import annotations

import asyncio
import uuid
from typing import Any

import pytest
from alembic import command
from alembic.config import Config
from alembic.script import ScriptDirectory
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.core.constants import ActorType, TenantStatus
from app.core.exceptions import ConflictError, NotFoundError
from app.core.platform_ops_constants import PLATFORM_TENANT_ID, PlatformHold
from app.core.tenancy import TenantContext
from app.db.session import tenant_session
from app.services.workspace_hold_service import WorkspaceHoldService
from tests.integration.conftest import PrivateStack, Workspace
from tests.integration.test_migrations import ROOT

REASON = "Abuse report #synthetic-17 (internal)"
_SCRIPT = ScriptDirectory(str(ROOT / "alembic")).get_revision("0707")
assert _SCRIPT is not None
PARENT = str(_SCRIPT.down_revision)
COLUMNS = {"platform_hold", "platform_hold_reason", "platform_hold_at"}


def _ctx(ws: Workspace) -> TenantContext:
    return TenantContext(tenant_id=ws.tenant_id, actor_type=ActorType.SYSTEM)


async def _rows(ws: Workspace, sql: str) -> list[Any]:
    async with tenant_session(_ctx(ws), ws.sessions) as s:
        return list((await s.execute(text(sql), {"id": ws.tenant_id})).mappings().all())


async def _audit(ws: Workspace) -> list[Any]:
    return await _rows(
        ws,
        "SELECT action, summary, changes, actor_type FROM audit_log "
        "WHERE subject_type = 'tenant' AND subject_id = :id "
        "AND changes -> 'platform_hold' IS NOT NULL ORDER BY created_at, id",
    )


async def _events(ws: Workspace) -> list[Any]:
    return await _rows(
        ws,
        "SELECT type, payload, actor_type FROM domain_events WHERE subject_type = 'tenant' "
        "AND subject_id = :id AND type IN ('workspace.held', 'workspace.released') ORDER BY id",
    )


async def test_hold_and_release_audit_and_events(ws: Workspace) -> None:
    service = WorkspaceHoldService(ws.sessions)
    held = await service.hold(
        ws.tenant_id, PlatformHold.SUSPENDED, reason=REASON, actor_label="ops:alice"
    )
    assert held.hold is PlatformHold.SUSPENDED
    assert held.reason == REASON
    assert held.since is not None
    assert (await service.state(ws.tenant_id)) == held
    assert len(await _audit(ws)) == 1
    assert len(await _events(ws)) == 1

    released = await service.release(
        ws.tenant_id, expected=PlatformHold.SUSPENDED, note="resolved", actor_label="ops:bob"
    )
    assert (released.hold, released.reason, released.since) == (None, None, None)
    assert (await service.state(ws.tenant_id)).hold is None

    audit = await _audit(ws)
    events = await _events(ws)
    assert [a["changes"]["platform_hold"] for a in audit] == [
        {"from": None, "to": "suspended"},
        {"from": "suspended", "to": None},
    ]
    # The tenant's audit names EximFlow, never the operator.
    assert [a["changes"]["by"] for a in audit] == ["EximFlow", "EximFlow"]
    assert "ops:alice" not in str(audit) + str(events)
    assert "ops:bob" not in str(audit) + str(events)
    assert [a["summary"] for a in audit] == [
        "Workspace paused by EximFlow",
        "Workspace resumed by EximFlow",
    ]
    assert {a["actor_type"] for a in audit} == {"system"}
    assert [(e["type"], e["payload"]) for e in events] == [
        ("workspace.held", {"hold": "suspended"}),
        ("workspace.released", {"hold": "suspended"}),
    ]
    assert {e["actor_type"] for e in events} == {"system"}
    # The internal reason and note never reach the tenant's audit or events.
    assert REASON not in str(audit) + str(events)
    assert "resolved" not in str(audit) + str(events)


async def test_conflicts(ws: Workspace) -> None:
    service = WorkspaceHoldService(ws.sessions)
    with pytest.raises(ConflictError) as not_held:
        await service.release(
            ws.tenant_id, expected=PlatformHold.SUSPENDED, note=None, actor_label="ops"
        )
    assert (not_held.value.details or {}).get("code") == "workspace_not_held"

    await service.hold(ws.tenant_id, PlatformHold.PENDING_APPROVAL, reason=None, actor_label="ops")
    for second in PlatformHold:
        with pytest.raises(ConflictError) as again:
            await service.hold(ws.tenant_id, second, reason=REASON, actor_label="ops")
        assert (again.value.details or {}).get("code") == "workspace_already_held"
    with pytest.raises(ConflictError) as wrong:
        await service.release(
            ws.tenant_id, expected=PlatformHold.DECLINED, note=None, actor_label="ops"
        )
    assert (wrong.value.details or {}).get("code") == "workspace_not_held"
    # Refusals changed nothing: still the first hold, one audit row and one event.
    assert (await service.state(ws.tenant_id)).hold is PlatformHold.PENDING_APPROVAL
    assert len(await _audit(ws)) == 1
    assert len(await _events(ws)) == 1


async def test_platform_and_unknown_404(
    ws: Workspace, owner_sessions: async_sessionmaker[AsyncSession]
) -> None:
    service = WorkspaceHoldService(ws.sessions)
    for tenant_id in (PLATFORM_TENANT_ID, uuid.uuid4()):
        with pytest.raises(NotFoundError) as missing:
            await service.hold(tenant_id, PlatformHold.SUSPENDED, reason=None, actor_label="ops")
        assert (missing.value.details or {}).get("code") == "workspace_not_found"
        with pytest.raises(NotFoundError):
            await service.release(
                tenant_id, expected=PlatformHold.SUSPENDED, note=None, actor_label="ops"
            )
    # A deleted workspace is unknown too.
    async with owner_sessions() as s, s.begin():
        await s.execute(
            text("UPDATE tenants SET status = :st WHERE id = :id"),
            {"st": TenantStatus.DELETED.value, "id": ws.tenant_id},
        )
    with pytest.raises(NotFoundError):
        await service.hold(ws.tenant_id, PlatformHold.SUSPENDED, reason=None, actor_label="ops")
    with pytest.raises(NotFoundError):
        await service.state(ws.tenant_id)


async def _schema(stack: PrivateStack) -> tuple[set[str], set[str], set[str]]:
    async with stack.owner_engine.connect() as conn:
        columns = set(
            (
                await conn.execute(
                    text(
                        "SELECT column_name FROM information_schema.columns "
                        "WHERE table_name = 'tenants' AND column_name LIKE 'platform_hold%'"
                    )
                )
            ).scalars()
        )
        checks = set(
            (
                await conn.execute(
                    text(
                        "SELECT conname FROM pg_constraint WHERE conrelid = 'tenants'::regclass "
                        "AND conname = 'ck_tenants_platform_hold_valid'"
                    )
                )
            ).scalars()
        )
        indexes = set(
            (
                await conn.execute(
                    text(
                        "SELECT indexdef FROM pg_indexes WHERE tablename = 'tenants' "
                        "AND indexname = 'ix_tenants_platform_hold'"
                    )
                )
            ).scalars()
        )
    return columns, checks, indexes


async def _lookups(stack: PrivateStack) -> tuple[bool, bool, bool]:
    """Whether each due-work lookup reads the hold, and whether the scheduler role may read it."""
    async with stack.owner_engine.connect() as conn:
        rows = await conn.execute(
            text(
                "SELECT proname, pg_get_functiondef(oid) FROM pg_proc "
                "WHERE proname IN ('due_timer_tenants', 'due_outbox_tenants')"
            )
        )
        bodies: dict[str, str] = {str(r[0]): str(r[1]) for r in rows}
        granted = (
            await conn.execute(
                text(
                    "SELECT has_column_privilege('eximflow_scheduler', 'tenants', "
                    "'platform_hold', 'SELECT') "
                    "FROM information_schema.columns "
                    "WHERE table_name = 'tenants' AND column_name = 'platform_hold'"
                )
            )
        ).scalar_one_or_none()
    return (
        "platform_hold" in bodies["due_timer_tenants"],
        "platform_hold" in bodies["due_outbox_tenants"],
        bool(granted),
    )


async def test_migration_0707_columns(private_stack: PrivateStack) -> None:
    timer_fn, outbox_fn, granted = await _lookups(private_stack)
    assert (timer_fn, outbox_fn, granted) == (True, True, True)
    columns, checks, indexes = await _schema(private_stack)
    assert columns == COLUMNS
    assert checks == {"ck_tenants_platform_hold_valid"}
    (index,) = indexes
    assert "WHERE (platform_hold IS NOT NULL)" in index
    async with private_stack.owner_engine.connect() as conn:
        tenant = (await conn.execute(text("SELECT id FROM tenants LIMIT 1"))).scalar_one()
        with pytest.raises(Exception, match="ck_tenants_platform_hold_valid"):
            async with conn.begin_nested():
                await conn.execute(
                    text("UPDATE tenants SET platform_hold = 'frozen' WHERE id = :id"),
                    {"id": tenant},
                )
        await conn.rollback()

    cfg = Config(str(ROOT / "alembic.ini"))
    cfg.attributes["dsn"] = private_stack.settings.postgres_migrate_dsn
    await asyncio.to_thread(command.downgrade, cfg, PARENT)
    try:
        assert await _schema(private_stack) == (set(), set(), set())
        # 0057's definitions are back, and no grant is left (the column is gone).
        assert await _lookups(private_stack) == (False, False, False)
    finally:
        await asyncio.to_thread(command.upgrade, cfg, "head")
    columns, checks, indexes = await _schema(private_stack)
    assert columns == COLUMNS
    assert checks == {"ck_tenants_platform_hold_valid"}
    assert len(indexes) == 1
    assert await _lookups(private_stack) == (True, True, True)

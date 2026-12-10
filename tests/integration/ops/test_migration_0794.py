"""Migration 0794 (#717, ADR 0763): `workspace_usage_limits` (FORCE RLS, grants, CHECKs, one row
per workspace and key) and a clean downgrade (on a database of its own)."""

from __future__ import annotations

import asyncio
import uuid
from pathlib import Path

import pytest
from alembic import command
from alembic.config import Config
from alembic.script import ScriptDirectory
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError
from sqlalchemy.ext.asyncio import AsyncEngine

from app.db.session import tenant_session
from tests.integration.ai_credits.support import sys_ctx
from tests.integration.conftest import PrivateStack, Workspace

ROOT = Path(__file__).resolve().parents[3]
TABLE = "workspace_usage_limits"


async def _exists(engine: AsyncEngine) -> bool:
    async with engine.connect() as conn:
        return bool(await conn.scalar(text(f"SELECT to_regclass('{TABLE}') IS NOT NULL")))


async def test_rls_grants_and_checks(owner_engine: AsyncEngine) -> None:
    async with owner_engine.connect() as conn:
        flags = (
            await conn.execute(
                text("SELECT relrowsecurity, relforcerowsecurity FROM pg_class WHERE relname = :t"),
                {"t": TABLE},
            )
        ).one()
        assert tuple(flags) == (True, True)
        policy = await conn.scalar(
            text(
                "SELECT qual FROM pg_policies WHERE tablename = :t AND policyname = 'tenant_isolation'"
            ),
            {"t": TABLE},
        )
        assert policy is not None
        assert "app.tenant_id" in policy
        checks = set(
            (
                await conn.execute(
                    text(
                        "SELECT conname FROM pg_constraint WHERE contype = 'c'"
                        " AND conrelid = 'workspace_usage_limits'::regclass"
                    )
                )
            ).scalars()
        )
        assert checks == {
            "ck_workspace_usage_limits_key_valid",
            "ck_workspace_usage_limits_mode_valid",
            "ck_workspace_usage_limits_limit_value_range",
        }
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


async def test_checks_and_uniqueness(ws: Workspace) -> None:
    insert = (
        "INSERT INTO workspace_usage_limits (id, tenant_id, key, mode, limit_value)"
        " VALUES (:id, :t, :key, :mode, :v)"
    )

    def args(key: str, mode: str, value: object) -> dict[str, object]:
        return {"id": uuid.uuid4(), "t": ws.tenant_id, "key": key, "mode": mode, "v": value}

    async with tenant_session(sys_ctx(ws), ws.sessions) as s:
        for bad in (
            args("nonsense", "pause", 1),
            args("seats", "stop", 1),
            args("seats", "pause", -1),
            args("seats", "pause", 1_000_001),
        ):
            with pytest.raises(DBAPIError) as refused:
                async with s.begin_nested():
                    await s.execute(text(insert), bad)
            assert "check constraint" in str(refused.value), bad
        await s.execute(text(insert), args("seats", "pause", None))  # unlimited override
        with pytest.raises(DBAPIError) as twice:
            async with s.begin_nested():
                await s.execute(text(insert), args("seats", "alert_only", 5))
        assert "uq_workspace_usage_limits_tenant_id" in str(twice.value)


async def test_rls_hides_other_tenant(ws: Workspace, other_ws: Workspace) -> None:
    async with tenant_session(sys_ctx(ws), ws.sessions) as s:
        await s.execute(
            text(
                "INSERT INTO workspace_usage_limits (id, tenant_id, key, mode)"
                " VALUES (:id, :t, 'ai_drafts', 'pause')"
            ),
            {"id": uuid.uuid4(), "t": ws.tenant_id},
        )
    async with tenant_session(sys_ctx(other_ws), other_ws.sessions) as s:
        assert (await s.execute(text("SELECT 1 FROM workspace_usage_limits"))).all() == []
        with pytest.raises(DBAPIError) as refused:
            async with s.begin_nested():
                await s.execute(
                    text(
                        "INSERT INTO workspace_usage_limits (id, tenant_id, key, mode)"
                        " VALUES (:id, :t, 'seats', 'pause')"
                    ),
                    {"id": uuid.uuid4(), "t": ws.tenant_id},
                )
        assert "row-level security" in str(refused.value)


async def test_downgrade(private_stack: PrivateStack) -> None:
    # On a database of its own: a downgrade on the shared one would empty later tables.
    engine = private_stack.owner_engine
    cfg = Config(str(ROOT / "alembic.ini"))
    cfg.attributes["dsn"] = private_stack.settings.postgres_migrate_dsn
    # No `alembic upgrade` back: the module's database is dropped after this module, and one
    # migration per container is asserted by test_stack_settings (an upgrade on a private_
    # database fails it when both land on one worker). The upgrade itself ran into the template.
    assert await _exists(engine)
    script = ScriptDirectory.from_config(cfg).get_revision("0794")
    assert script is not None
    below = script.down_revision
    assert isinstance(below, str)
    await asyncio.to_thread(command.downgrade, cfg, below)
    assert not await _exists(engine)

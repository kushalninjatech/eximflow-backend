"""Migration 0791 (#741, ADR 0760): `platform_settings` (global), `ai_credit_policy_overrides`
(FORCE RLS, CHECKs), INSERT-only rate rows for the app role behind a never-retroactive trigger,
and a clean downgrade (on a database of its own)."""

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
SETTINGS = "platform_settings"
OVERRIDES = "ai_credit_policy_overrides"
TRIGGER = "ai_credit_rates_not_retroactive"
RATE_SQL = (
    "INSERT INTO ai_credit_rates (id, meter, credits_per_unit, effective_from, note)"
    " VALUES (:id, 'voice_minutes', 9, now() - make_interval(secs => :ago), 'Synthetic')"
)


async def _privileges(engine: AsyncEngine, table: str) -> set[str]:
    async with engine.connect() as conn:
        rows = await conn.execute(
            text(
                "SELECT privilege_type FROM information_schema.role_table_grants"
                " WHERE grantee = 'eximflow_app' AND table_name = :t"
            ),
            {"t": table},
        )
        return {r[0] for r in rows}


async def _exists(engine: AsyncEngine) -> tuple[bool, bool, bool]:
    async with engine.connect() as conn:
        settings = await conn.scalar(text("SELECT to_regclass('platform_settings') IS NOT NULL"))
        overrides = await conn.scalar(
            text("SELECT to_regclass('ai_credit_policy_overrides') IS NOT NULL")
        )
        trigger = await conn.scalar(
            text("SELECT count(*) FROM pg_trigger WHERE tgname = :t"), {"t": TRIGGER}
        )
    return bool(settings), bool(overrides), trigger == 1


async def test_tables_rls_and_grants(owner_engine: AsyncEngine) -> None:
    async with owner_engine.connect() as conn:
        rls = (
            await conn.execute(
                text(
                    "SELECT relname, relrowsecurity, relforcerowsecurity FROM pg_class"
                    " WHERE relname IN ('platform_settings', 'ai_credit_policy_overrides')"
                )
            )
        ).all()
        assert {r[0]: (r[1], r[2]) for r in rls} == {
            SETTINGS: (False, False),
            OVERRIDES: (True, True),
        }
        policy = await conn.scalar(
            text(
                "SELECT qual FROM pg_policies WHERE tablename = :t"
                " AND policyname = 'tenant_isolation'"
            ),
            {"t": OVERRIDES},
        )
        assert policy is not None
        assert "app.tenant_id" in policy
        checks = set(
            (
                await conn.execute(
                    text(
                        "SELECT conname FROM pg_constraint WHERE contype = 'c'"
                        " AND conrelid IN ('platform_settings'::regclass,"
                        " 'ai_credit_policy_overrides'::regclass)"
                    )
                )
            ).scalars()
        )
        assert checks == {
            "ck_platform_settings_key_format",
            "ck_ai_credit_policy_overrides_monthly_grant_range",
            "ck_ai_credit_policy_overrides_at_zero_valid",
            "ck_ai_credit_policy_overrides_runaway_multiple_range",
            "ck_ai_credit_policy_overrides_low_ratio_range",
        }
    assert await _privileges(owner_engine, SETTINGS) == {"SELECT", "INSERT", "UPDATE"}
    assert await _privileges(owner_engine, OVERRIDES) == {"SELECT", "INSERT", "UPDATE", "DELETE"}
    assert await _privileges(owner_engine, "ai_credit_rates") == {"SELECT", "INSERT"}
    assert await _exists(owner_engine) == (True, True, True)


async def test_rates_trigger_app_role_only(
    app_engine: AsyncEngine, owner_engine: AsyncEngine
) -> None:
    # Every insert is rolled back: the rate card is shared by every test on this database.
    async with app_engine.connect() as conn:
        trans = await conn.begin()
        try:
            await conn.execute(text(RATE_SQL), {"id": uuid.uuid4(), "ago": 0})
            with pytest.raises(DBAPIError) as refused:
                async with conn.begin_nested():
                    await conn.execute(text(RATE_SQL), {"id": uuid.uuid4(), "ago": 120})
            assert "effective_from in the past" in str(refused.value)
            assert getattr(refused.value.orig.__cause__, "sqlstate", None) == "23514"
            # The app role still cannot edit or remove a rate row.
            for sql in ("UPDATE ai_credit_rates SET note = 'x'", "DELETE FROM ai_credit_rates"):
                with pytest.raises(DBAPIError):
                    async with conn.begin_nested():
                        await conn.execute(text(sql))
        finally:
            await trans.rollback()
    # The migration role (seed, `set-rate`) is not the app role: a past row is accepted.
    async with owner_engine.connect() as conn:
        trans = await conn.begin()
        try:
            await conn.execute(text(RATE_SQL), {"id": uuid.uuid4(), "ago": 86_400})
        finally:
            await trans.rollback()


async def test_override_checks(ws: Workspace) -> None:
    bad = [
        "monthly_grant = -1",
        "monthly_grant = 1000001",
        "at_zero = 'stop'",
        "runaway_multiple = 0.5",
        "runaway_multiple = 1001",
        "low_ratio = 1",
        "low_ratio = -0.1",
    ]
    async with tenant_session(sys_ctx(ws), ws.sessions) as s:
        for clause in bad:
            column, value = (part.strip() for part in clause.split("="))
            with pytest.raises(DBAPIError) as refused:
                async with s.begin_nested():
                    await s.execute(
                        text(
                            f"INSERT INTO ai_credit_policy_overrides (id, tenant_id, {column})"
                            f" VALUES (:id, :t, {value})"
                        ),
                        {"id": uuid.uuid4(), "t": ws.tenant_id},
                    )
            assert "check constraint" in str(refused.value), clause
        # All NULL (inherit everything) is allowed; a second row for the workspace is not.
        await s.execute(
            text("INSERT INTO ai_credit_policy_overrides (id, tenant_id) VALUES (:id, :t)"),
            {"id": uuid.uuid4(), "t": ws.tenant_id},
        )
        with pytest.raises(DBAPIError) as twice:
            async with s.begin_nested():
                await s.execute(
                    text(
                        "INSERT INTO ai_credit_policy_overrides (id, tenant_id, low_ratio)"
                        " VALUES (:id, :t, 0.5)"
                    ),
                    {"id": uuid.uuid4(), "t": ws.tenant_id},
                )
        assert "uq_ai_credit_policy_overrides_tenant_id" in str(twice.value)
        # A bad setting key is refused.
        with pytest.raises(DBAPIError):
            async with s.begin_nested():
                await s.execute(
                    text("INSERT INTO platform_settings (key, value) VALUES ('Bad-Key', '{}')")
                )


async def test_override_rls_hides_other_tenant(ws: Workspace, other_ws: Workspace) -> None:
    async with tenant_session(sys_ctx(ws), ws.sessions) as s:
        await s.execute(
            text(
                "INSERT INTO ai_credit_policy_overrides (id, tenant_id, low_ratio)"
                " VALUES (:id, :t, 0.5)"
            ),
            {"id": uuid.uuid4(), "t": ws.tenant_id},
        )
    async with tenant_session(sys_ctx(other_ws), other_ws.sessions) as s:
        seen = (await s.execute(text("SELECT tenant_id FROM ai_credit_policy_overrides"))).all()
        assert seen == []
        assert (
            await s.execute(text("UPDATE ai_credit_policy_overrides SET low_ratio = 0.9"))
        ).rowcount == 0  # type: ignore[attr-defined]
        assert (await s.execute(text("DELETE FROM ai_credit_policy_overrides"))).rowcount == 0  # type: ignore[attr-defined]
        with pytest.raises(DBAPIError) as refused:
            async with s.begin_nested():
                await s.execute(
                    text("INSERT INTO ai_credit_policy_overrides (id, tenant_id) VALUES (:id, :t)"),
                    {"id": uuid.uuid4(), "t": ws.tenant_id},
                )
        assert "row-level security" in str(refused.value)
    async with tenant_session(sys_ctx(ws), ws.sessions) as s:
        mine = (
            await s.execute(text("SELECT tenant_id, low_ratio FROM ai_credit_policy_overrides"))
        ).all()
        assert [(r[0], str(r[1])) for r in mine] == [(ws.tenant_id, "0.5000")]


async def test_downgrade(private_stack: PrivateStack) -> None:
    # On a database of its own: a downgrade on the shared one would empty later tables.
    engine = private_stack.owner_engine
    cfg = Config(str(ROOT / "alembic.ini"))
    cfg.attributes["dsn"] = private_stack.settings.postgres_migrate_dsn
    try:
        # The revision 0791 sits on (re-chained at each train), not a literal id.
        script = ScriptDirectory.from_config(cfg).get_revision("0791")
        assert script is not None
        below = script.down_revision
        assert isinstance(below, str)
        await asyncio.to_thread(command.downgrade, cfg, below)
        assert await _exists(engine) == (False, False, False)
        assert await _privileges(engine, "ai_credit_rates") == {"SELECT"}
        async with engine.connect() as conn:
            fn = await conn.scalar(
                text("SELECT count(*) FROM pg_proc WHERE proname = :f"), {"f": TRIGGER}
            )
        assert fn == 0
    finally:
        await asyncio.to_thread(command.upgrade, cfg, "head")
    assert await _exists(engine) == (True, True, True)
    assert await _privileges(engine, "ai_credit_rates") == {"SELECT", "INSERT"}

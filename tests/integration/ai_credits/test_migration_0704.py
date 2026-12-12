"""Migration 0704 (ADR 0702): the four AI credit tables, their RLS and grants, the seeded rate card
and a clean downgrade (on a database of its own)."""

from __future__ import annotations

import asyncio
from decimal import Decimal
from pathlib import Path

from alembic import command
from alembic.config import Config
from alembic.script import ScriptDirectory
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine

from app.core.ai_credits import DEFAULT_RATES, SEED_EFFECTIVE_FROM
from app.core.ai_usage import Meter
from tests.integration.conftest import PrivateStack

ROOT = Path(__file__).resolve().parents[3]
TENANT_TABLES = (
    "ai_credit_accounts",
    "ai_credit_entries",
    "ai_credit_requests",
    "ai_credit_policy_overrides",  # 0791 (#741)
)
TABLES = (*TENANT_TABLES, "ai_credit_rates")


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


async def _tables(engine: AsyncEngine) -> set[str]:
    async with engine.connect() as conn:
        rows = await conn.execute(
            text("SELECT relname FROM pg_class WHERE relkind = 'r' AND relname LIKE 'ai_credit_%'")
        )
        return {r[0] for r in rows}


async def test_tables_rls_and_grants(owner_engine: AsyncEngine) -> None:
    assert await _tables(owner_engine) == set(TABLES)
    async with owner_engine.connect() as conn:
        for table in TENANT_TABLES:
            row = (
                await conn.execute(
                    text(
                        "SELECT relrowsecurity, relforcerowsecurity,"
                        " pg_get_userbyid(relowner) FROM pg_class WHERE relname = :t"
                    ),
                    {"t": table},
                )
            ).one()
            assert (row[0], row[1]) == (True, True), table
            assert row[2] != "eximflow_app"
            policy = await conn.scalar(
                text(
                    "SELECT qual FROM pg_policies WHERE tablename = :t"
                    " AND policyname = 'tenant_isolation'"
                ),
                {"t": table},
            )
            assert policy is not None
            assert "app.tenant_id" in policy
        rates_rls = await conn.scalar(
            text("SELECT relrowsecurity FROM pg_class WHERE relname = 'ai_credit_rates'")
        )
        assert rates_rls is False
    assert await _privileges(owner_engine, "ai_credit_rates") == {"SELECT", "INSERT"}  # 0791 (#741)
    assert await _privileges(owner_engine, "ai_credit_entries") == {"SELECT", "INSERT", "DELETE"}
    for table in ("ai_credit_accounts", "ai_credit_requests"):
        assert await _privileges(owner_engine, table) == {"SELECT", "INSERT", "UPDATE", "DELETE"}


async def test_seed_equals_default_rates(owner_engine: AsyncEngine) -> None:
    async with owner_engine.connect() as conn:
        rows = (
            await conn.execute(
                text(
                    "SELECT meter, credits_per_unit, note FROM ai_credit_rates"
                    " WHERE effective_from = :at"
                ),
                {"at": SEED_EFFECTIVE_FROM},
            )
        ).all()
    assert {Meter(r[0]): Decimal(r[1]) for r in rows} == DEFAULT_RATES
    assert len(rows) == len(Meter)
    assert {r[2] for r in rows} == {"Seeded default: 1 credit ≈ INR 1 internal cost"}


async def test_downgrade(private_stack: PrivateStack) -> None:
    # On a database of its own: a downgrade on the shared one would empty later tables.
    engine = private_stack.owner_engine
    cfg = Config(str(ROOT / "alembic.ini"))
    cfg.attributes["dsn"] = private_stack.settings.postgres_migrate_dsn
    script = ScriptDirectory.from_config(cfg).get_revision("0704")
    assert script is not None
    assert isinstance(script.down_revision, str)
    try:
        await asyncio.to_thread(command.downgrade, cfg, script.down_revision)
        assert await _tables(engine) == set()
    finally:
        await asyncio.to_thread(command.upgrade, cfg, "head")
    assert await _tables(engine) == set(TABLES)
    assert await _privileges(engine, "ai_credit_entries") == {"SELECT", "INSERT", "DELETE"}

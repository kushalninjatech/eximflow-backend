"""Migration 0002: tables, grants, model parity, and a clean downgrade/upgrade cycle."""

from __future__ import annotations

import asyncio

import asyncpg
from alembic import command
from alembic.autogenerate import compare_metadata
from alembic.config import Config
from alembic.runtime.migration import MigrationContext
from pydantic import SecretStr
from sqlalchemy import text
from sqlalchemy.engine import Connection
from sqlalchemy.ext.asyncio import AsyncEngine

from app.core.config import Settings
from app.db.base import Base
from app.db.rls import APP_ROLE
from app.models.reference import REFERENCE_TABLES
from tests.integration.conftest import ROOT

PRIVILEGES = ("SELECT", "INSERT", "UPDATE", "DELETE", "TRUNCATE", "REFERENCES", "TRIGGER")


async def test_every_reference_table_exists_and_is_select_only_for_the_app(
    owner_engine: AsyncEngine,
) -> None:
    async with owner_engine.connect() as conn:
        for table in REFERENCE_TABLES:
            granted = {
                p
                for p in PRIVILEGES
                if (
                    await conn.execute(
                        text("SELECT has_table_privilege(:role, :table, :p)"),
                        {"role": APP_ROLE, "table": table, "p": p},
                    )
                ).scalar()
            }
            assert granted == {"SELECT"}, table


async def test_reference_tables_have_no_rls(owner_engine: AsyncEngine) -> None:
    async with owner_engine.connect() as conn:
        rows = (
            await conn.execute(
                text("SELECT relname FROM pg_class WHERE relrowsecurity AND relname = ANY(:t)"),
                {"t": list(REFERENCE_TABLES)},
            )
        ).all()
    assert rows == []


def _diff(conn: Connection) -> list[object]:
    ctx = MigrationContext.configure(conn, opts={"compare_type": True})
    tables = set(REFERENCE_TABLES)
    diffs = compare_metadata(ctx, Base.metadata)

    def touches_reference(d: object) -> bool:
        items = d if isinstance(d, list) else [d]
        for item in items:
            for part in item if isinstance(item, tuple) else (item,):
                if isinstance(part, str) and part in tables:  # ('modify_type', None, table, ...)
                    return True
                name = getattr(part, "name", None)
                table = getattr(getattr(part, "table", None), "name", None)
                if name in tables or table in tables:
                    return True
        return False

    return [d for d in diffs if touches_reference(d)]


async def test_migration_matches_the_models(owner_engine: AsyncEngine) -> None:
    async with owner_engine.connect() as conn:
        diffs = await conn.run_sync(_diff)
    assert diffs == []


def _superuser_dsn(settings: Settings, db: str) -> str:
    host = settings.postgres_migrate_dsn.get_secret_value().split("@", 1)[1].rsplit("/", 1)[0]
    return f"postgresql://postgres:postgres@{host}/{db}"


async def _make_scratch_db(settings: Settings, name: str) -> None:
    conn = await asyncpg.connect(_superuser_dsn(settings, "eximflow"))
    try:
        await conn.execute(f'DROP DATABASE IF EXISTS "{name}"')
        await conn.execute(f'CREATE DATABASE "{name}" OWNER eximflow_owner')
    finally:
        await conn.close()
    conn = await asyncpg.connect(_superuser_dsn(settings, name))
    try:
        await conn.execute("ALTER SCHEMA public OWNER TO eximflow_owner")
        await conn.execute("GRANT USAGE ON SCHEMA public TO eximflow_app")
        await conn.execute("REVOKE CREATE ON SCHEMA public FROM PUBLIC")
    finally:
        await conn.close()


async def _tables(settings: Settings, name: str) -> set[str]:
    conn = await asyncpg.connect(_superuser_dsn(settings, name))
    try:
        rows = await conn.fetch("SELECT tablename FROM pg_tables WHERE schemaname = 'public'")
    finally:
        await conn.close()
    return {r["tablename"] for r in rows} & set(REFERENCE_TABLES)


def test_downgrade_and_upgrade_round_trip(stack_settings: Settings) -> None:
    # Sync test: Alembic's env.py runs its own event loop. A scratch database keeps the shared
    # one (and the data other tests loaded) untouched.
    name = "eximflow_migration_cycle"
    asyncio.run(_make_scratch_db(stack_settings, name))
    owner = stack_settings.postgres_migrate_dsn.get_secret_value().rsplit("/", 1)[0]
    cfg = Config(str(ROOT / "alembic.ini"))
    cfg.attributes["dsn"] = SecretStr(f"{owner}/{name}")

    command.upgrade(cfg, "head")
    assert asyncio.run(_tables(stack_settings, name)) == set(REFERENCE_TABLES)
    command.downgrade(cfg, "0001")
    assert asyncio.run(_tables(stack_settings, name)) == set()
    command.upgrade(cfg, "head")
    assert asyncio.run(_tables(stack_settings, name)) == set(REFERENCE_TABLES)

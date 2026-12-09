"""Migration 0042 round trip on a populated database: roles map back to `ops` and forward to
`operations`, the new tables go and come back, and the models still match the migration."""

from __future__ import annotations

import asyncio
from pathlib import Path

import httpx
from alembic import command
from alembic.autogenerate import compare_metadata
from alembic.config import Config
from alembic.runtime.migration import MigrationContext
from alembic.script import ScriptDirectory
from sqlalchemy import text
from sqlalchemy.engine import Connection
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession

from app.core.config import Settings
from app.core.constants import Role
from app.db.base import Base
from app.seed.reference import load_reference
from tests.integration.access.conftest import add_member
from tests.integration.access.test_access_rls import TABLES
from tests.integration.conftest import Workspace
from tests.integration.downgrade_helpers import clear_downgrade_blockers

ROOT = Path(__file__).resolve().parents[3]


async def roles(owner_engine: AsyncEngine, ws: Workspace) -> list[str]:
    async with owner_engine.begin() as conn:
        await conn.execute(
            text("SELECT set_config('app.tenant_id', :t, true)"), {"t": str(ws.tenant_id)}
        )
        rows = await conn.execute(text("SELECT role FROM memberships ORDER BY role"))
        return [str(r[0]) for r in rows]


async def tables(owner_engine: AsyncEngine) -> set[str]:
    async with owner_engine.connect() as conn:
        rows = await conn.execute(
            text("SELECT tablename FROM pg_tables WHERE schemaname = 'public'")
        )
        return {str(r[0]) for r in rows}


# Tables 0042 creates or changes.
TOUCHED = {
    *TABLES,
    "memberships",
    "tenants",
    "parties",
    "quotations",
    "sales_orders",
    "payments_received",
}


def _diff(conn: Connection) -> list[object]:
    mc = MigrationContext.configure(conn, opts={"compare_type": True})

    def touches(d: object) -> bool:
        items = d if isinstance(d, list) else [d]
        for item in items:
            for part in item if isinstance(item, tuple) else (item,):
                name = getattr(part, "name", None) or getattr(
                    getattr(part, "table", None), "name", None
                )
                if name in TOUCHED:
                    return True
        return False

    return [d for d in compare_metadata(mc, Base.metadata) if touches(d)]


async def test_round_trip_maps_roles_and_restores_the_schema(
    client: httpx.AsyncClient,
    ws: Workspace,
    stack_settings: Settings,
    owner_engine: AsyncEngine,
) -> None:
    for role in (Role.OPERATIONS, Role.SALES, Role.PURCHASING, Role.FINANCE):
        await add_member(client, ws, role)
    cfg = Config(str(ROOT / "alembic.ini"))
    cfg.attributes["dsn"] = stack_settings.postgres_migrate_dsn
    # 0042's parent, whatever the chain is (branches are re-chained at merge).
    script = ScriptDirectory.from_config(cfg).get_revision("0042")
    assert script is not None
    assert isinstance(script.down_revision, str)
    parent = script.down_revision
    try:
        await clear_downgrade_blockers(owner_engine)
        await asyncio.to_thread(command.downgrade, cfg, parent)
        assert await roles(owner_engine, ws) == ["finance", "ops", "ops", "ops", "owner"]
        assert not await tables(owner_engine) & set(TABLES)
    finally:
        await asyncio.to_thread(command.upgrade, cfg, "head")
        # The round trip runs on the shared test database: migrations after 0042 come back empty
        # (e.g. ports.time_zone), so reload reference data for the tests that run after this one.
        async with AsyncSession(owner_engine) as s, s.begin():
            await load_reference(s)
    # Sales and purchasing became ops on the way down and come back as operations.
    assert await roles(owner_engine, ws) == [
        "finance", "operations", "operations", "operations", "owner"
    ]  # fmt: skip
    assert set(TABLES) <= await tables(owner_engine)
    async with owner_engine.connect() as conn:
        assert await conn.run_sync(_diff) == []

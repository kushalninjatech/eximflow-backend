"""Migration 0911 (#266): `company_bank_accounts.statement_csv_rule` jsonb NULL, and a clean
downgrade (on a database of its own)."""

from __future__ import annotations

import asyncio
from pathlib import Path

from alembic import command
from alembic.config import Config
from alembic.script import ScriptDirectory
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine

from tests.integration.conftest import PrivateStack

ROOT = Path(__file__).resolve().parents[3]


async def _column(engine: AsyncEngine) -> tuple[str, str] | None:
    async with engine.connect() as conn:
        row = (
            await conn.execute(
                text(
                    "SELECT data_type, is_nullable FROM information_schema.columns"
                    " WHERE table_name = 'company_bank_accounts'"
                    " AND column_name = 'statement_csv_rule'"
                )
            )
        ).first()
        return (row[0], row[1]) if row is not None else None


async def test_upgrade_downgrade(private_stack: PrivateStack) -> None:
    engine = private_stack.owner_engine
    assert await _column(engine) == ("jsonb", "YES")
    cfg = Config(str(ROOT / "alembic.ini"))
    cfg.attributes["dsn"] = private_stack.settings.postgres_migrate_dsn
    script = ScriptDirectory.from_config(cfg).get_revision("0911")
    assert script is not None
    below = script.down_revision
    assert isinstance(below, str)
    # Step down to 0911 first: migrations re-chained on top of it come off before it does.
    try:
        await asyncio.to_thread(command.downgrade, cfg, "0911")
        await asyncio.to_thread(command.downgrade, cfg, below)
        assert await _column(engine) is None
    finally:
        await asyncio.to_thread(command.upgrade, cfg, "head")
    assert await _column(engine) == ("jsonb", "YES")

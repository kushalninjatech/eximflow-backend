"""Migration 0884 (#883): `company_bank_accounts.bank_party_id` with its key and index, row-level
security intact, and a clean downgrade (on a database of its own)."""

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
TABLE = "company_bank_accounts"


async def _rls(engine: AsyncEngine) -> tuple[bool, bool]:
    async with engine.connect() as conn:
        row = (
            await conn.execute(
                text(
                    "SELECT relrowsecurity, relforcerowsecurity FROM pg_class"
                    " WHERE relname = :t AND relkind = 'r'"
                ),
                {"t": TABLE},
            )
        ).one()
        return bool(row[0]), bool(row[1])


async def _names(engine: AsyncEngine, sql: str) -> set[str]:
    async with engine.connect() as conn:
        return set((await conn.execute(text(sql), {"t": TABLE})).scalars())


COLUMNS = "SELECT column_name FROM information_schema.columns WHERE table_name = :t"
FKS = "SELECT conname FROM pg_constraint WHERE contype = 'f' AND conrelid = CAST(:t AS regclass)"
INDEXES = "SELECT indexname FROM pg_indexes WHERE tablename = :t"
POLICIES = "SELECT policyname FROM pg_policies WHERE tablename = :t"


async def test_upgrade_downgrade(private_stack: PrivateStack) -> None:
    engine = private_stack.owner_engine
    assert await _rls(engine) == (True, True)
    assert "tenant_isolation" in await _names(engine, POLICIES)
    assert "bank_party_id" in await _names(engine, COLUMNS)
    assert "fk_company_bank_accounts_bank_party_id_parties" in await _names(engine, FKS)
    assert "ix_company_bank_accounts_bank_party_id" in await _names(engine, INDEXES)
    async with engine.connect() as conn:
        rule = (
            await conn.execute(
                text(
                    "SELECT CAST(confdeltype AS text) FROM pg_constraint"
                    " WHERE conname = 'fk_company_bank_accounts_bank_party_id_parties'"
                )
            )
        ).scalar_one()
    assert rule == "r"  # ON DELETE RESTRICT

    cfg = Config(str(ROOT / "alembic.ini"))
    cfg.attributes["dsn"] = private_stack.settings.postgres_migrate_dsn
    script = ScriptDirectory.from_config(cfg).get_revision("0884")
    assert script is not None
    below = script.down_revision
    assert isinstance(below, str)
    # Step down to 0884 first: migrations re-chained on top of it come off before it does.
    await asyncio.to_thread(command.downgrade, cfg, "0884")
    await asyncio.to_thread(command.downgrade, cfg, below)
    assert "bank_party_id" not in await _names(engine, COLUMNS)
    assert "fk_company_bank_accounts_bank_party_id_parties" not in await _names(engine, FKS)
    assert "ix_company_bank_accounts_bank_party_id" not in await _names(engine, INDEXES)
    # The table keeps its row-level security.
    assert await _rls(engine) == (True, True)
    assert "tenant_isolation" in await _names(engine, POLICIES)

    await asyncio.to_thread(command.upgrade, cfg, "0884")
    assert "bank_party_id" in await _names(engine, COLUMNS)

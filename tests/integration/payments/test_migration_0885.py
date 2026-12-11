"""Migration 0885 (#884): `proceeds_bank_confirmations` with forced RLS, its check, keys and
entity trigger, and a clean downgrade (on a database of its own)."""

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
TABLE = "proceeds_bank_confirmations"


async def _flags(engine: AsyncEngine) -> tuple[bool, bool] | None:
    async with engine.connect() as conn:
        row = (
            await conn.execute(
                text(
                    "SELECT relrowsecurity, relforcerowsecurity FROM pg_class"
                    " WHERE relname = :t AND relkind = 'r'"
                ),
                {"t": TABLE},
            )
        ).first()
        return (bool(row[0]), bool(row[1])) if row is not None else None


async def _names(engine: AsyncEngine, sql: str) -> set[str]:
    async with engine.connect() as conn:
        return set((await conn.execute(text(sql), {"t": TABLE})).scalars())


async def test_upgrade_downgrade(private_stack: PrivateStack) -> None:
    # On a database of its own: a downgrade on the shared one would empty later tables.
    engine = private_stack.owner_engine
    assert await _flags(engine) == (True, True)
    assert await _names(
        engine,
        "SELECT policyname FROM pg_policies WHERE tablename = :t",
    ) == {"tenant_isolation"}
    constraints = await _names(
        engine,
        "SELECT conname FROM pg_constraint WHERE conrelid = CAST(:t AS regclass)",
    )
    assert {
        "ck_proceeds_bank_confirmations_bank_status_valid",
        "fk_proceeds_bank_confirmations_entity_id_legal_entities",
        "pk_proceeds_bank_confirmations",
    } <= constraints
    # Postgres keeps the first 63 characters of the declaration key's name.
    assert any(
        c.startswith("fk_proceeds_bank_confirmations_customs_declaration_id") for c in constraints
    )
    indexes = await _names(engine, "SELECT indexname FROM pg_indexes WHERE tablename = :t")
    assert "uq_proceeds_bank_confirmations_declaration" in indexes
    triggers = await _names(
        engine,
        "SELECT tgname FROM pg_trigger WHERE tgrelid = CAST(:t AS regclass) AND NOT tgisinternal",
    )
    assert "trg_proceeds_bank_confirmations_entity" in triggers

    cfg = Config(str(ROOT / "alembic.ini"))
    cfg.attributes["dsn"] = private_stack.settings.postgres_migrate_dsn
    script = ScriptDirectory.from_config(cfg).get_revision("0885")
    assert script is not None
    below = script.down_revision
    assert isinstance(below, str)
    # Step down to 0885 first: migrations re-chained on top of it come off before it does.
    await asyncio.to_thread(command.downgrade, cfg, "0885")
    await asyncio.to_thread(command.downgrade, cfg, below)
    assert await _flags(engine) is None

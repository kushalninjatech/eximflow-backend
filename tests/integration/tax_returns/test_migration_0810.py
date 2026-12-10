"""Migration 0810 (#864): `tax_return_uploads` and `tax_return_lines` with forced RLS, their
checks and keys, and a clean downgrade (on a database of its own)."""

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
TABLES = ("tax_return_uploads", "tax_return_lines")


async def _flags(engine: AsyncEngine) -> dict[str, tuple[bool, bool]]:
    async with engine.connect() as conn:
        rows = await conn.execute(
            text(
                "SELECT relname, relrowsecurity, relforcerowsecurity FROM pg_class"
                " WHERE relname = ANY(:t) AND relkind = 'r'"
            ),
            {"t": list(TABLES)},
        )
        return {name: (bool(r), bool(f)) for name, r, f in rows.all()}


async def _names(engine: AsyncEngine, sql: str) -> set[str]:
    async with engine.connect() as conn:
        return set((await conn.execute(text(sql))).scalars())


async def test_upgrade_downgrade(private_stack: PrivateStack) -> None:
    # On a database of its own: a downgrade on the shared one would empty later tables. The
    # upgrade itself ran into the template (one migration run per container).
    engine = private_stack.owner_engine
    assert await _flags(engine) == {t: (True, True) for t in TABLES}
    policies = await _names(
        engine,
        "SELECT tablename FROM pg_policies WHERE policyname = 'tenant_isolation'"
        " AND tablename IN ('tax_return_uploads', 'tax_return_lines')",
    )
    assert policies == set(TABLES)
    checks = await _names(
        engine,
        "SELECT conname FROM pg_constraint WHERE contype = 'c' AND conrelid IN"
        " ('tax_return_uploads'::regclass, 'tax_return_lines'::regclass)",
    )
    assert {
        "ck_tax_return_uploads_kind_code_format",
        "ck_tax_return_uploads_period_format",
        "ck_tax_return_uploads_version_positive",
        "ck_tax_return_uploads_line_count_non_negative",
        "ck_tax_return_lines_invoice_value_non_negative",
        "ck_tax_return_lines_taxable_value_non_negative",
        "ck_tax_return_lines_tax_amount_non_negative",
        "ck_tax_return_lines_cess_amount_non_negative",
    } <= checks
    indexes = await _names(
        engine,
        "SELECT indexname FROM pg_indexes WHERE tablename IN"
        " ('tax_return_uploads', 'tax_return_lines')",
    )
    assert {
        "uq_tax_return_uploads_version",
        "uq_tax_return_uploads_current",
        "ix_tax_return_uploads_recent",
        "uq_tax_return_lines_line_no",
        "ix_tax_return_lines_upload_id",
    } <= indexes

    cfg = Config(str(ROOT / "alembic.ini"))
    cfg.attributes["dsn"] = private_stack.settings.postgres_migrate_dsn
    script = ScriptDirectory.from_config(cfg).get_revision("0810")
    assert script is not None
    below = script.down_revision
    assert isinstance(below, str)
    await asyncio.to_thread(command.downgrade, cfg, below)
    assert await _flags(engine) == {}

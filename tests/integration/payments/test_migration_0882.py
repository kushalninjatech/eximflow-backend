"""Migration 0882 (#880): refund account status columns on `company_bank_accounts`, existing rows
read `none`, and a clean downgrade (on a database of its own)."""

from __future__ import annotations

import asyncio
import uuid
from pathlib import Path

from alembic import command
from alembic.config import Config
from alembic.script import ScriptDirectory
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine

from tests.integration.conftest import PrivateStack

ROOT = Path(__file__).resolve().parents[3]
COLUMNS = {"refund_account_status", "refund_account_checked_on", "refund_account_note"}
CHECK = "ck_company_bank_accounts_refund_account_status_valid"


async def _columns(engine: AsyncEngine) -> dict[str, tuple[str, str | None]]:
    async with engine.connect() as conn:
        rows = await conn.execute(
            text(
                "SELECT column_name, is_nullable, column_default FROM information_schema.columns"
                " WHERE table_name = 'company_bank_accounts' AND column_name LIKE 'refund_%'"
            )
        )
        return {name: (nullable, default) for name, nullable, default in rows.all()}


async def _checks(engine: AsyncEngine) -> set[str]:
    async with engine.connect() as conn:
        rows = await conn.execute(
            text(
                "SELECT conname FROM pg_constraint WHERE contype = 'c'"
                " AND conrelid = 'company_bank_accounts'::regclass"
            )
        )
        return set(rows.scalars())


async def test_upgrade_downgrade(private_stack: PrivateStack) -> None:
    engine = private_stack.owner_engine
    cols = await _columns(engine)
    assert set(cols) == COLUMNS
    nullable, default = cols["refund_account_status"]
    assert nullable == "NO"
    assert default is not None
    assert "'none'" in default
    assert cols["refund_account_checked_on"][0] == "YES"
    assert cols["refund_account_note"][0] == "YES"
    assert CHECK in await _checks(engine)

    cfg = Config(str(ROOT / "alembic.ini"))
    cfg.attributes["dsn"] = private_stack.settings.postgres_migrate_dsn
    script = ScriptDirectory.from_config(cfg).get_revision("0882")
    assert script is not None
    below = script.down_revision
    assert isinstance(below, str)
    await asyncio.to_thread(command.downgrade, cfg, below)
    assert await _columns(engine) == {}
    assert CHECK not in await _checks(engine)

    # A row written before 0882 reads `none` after the upgrade (the server default fills it).
    tenant, account = uuid.uuid4(), uuid.uuid4()
    async with engine.begin() as conn:
        await conn.execute(text(f"SET LOCAL app.tenant_id = '{tenant}'"))
        await conn.execute(
            text(
                "INSERT INTO tenants (id, name, slug, status, home_cell, country, base_currency,"
                " timezone, locale, fiscal_year_start_month, trade_roles, signatories) VALUES"
                " (:t, 'syn-0882', :slug, 'active', 'it-1', 'IN', 'INR', 'UTC', 'en', 4,"
                " ARRAY['exporter'], CAST('[]' AS jsonb))"
            ),
            {"t": tenant, "slug": f"syn-0882-{tenant.hex[-8:]}"},
        )
        await conn.execute(
            text(
                "INSERT INTO company_bank_accounts (id, tenant_id, kind, label, currency, country,"
                " account_holder, bank_name, account_number, is_default, version) VALUES"
                " (:a, :t, 'current', 'Synthetic INR', 'INR', 'IN', 'x', 'y', 'z', false, 1)"
            ),
            {"a": account, "t": tenant},
        )
    await asyncio.to_thread(command.upgrade, cfg, "head")
    assert set(await _columns(engine)) == COLUMNS
    async with engine.begin() as conn:
        await conn.execute(text(f"SET LOCAL app.tenant_id = '{tenant}'"))
        row = await conn.execute(
            text(
                "SELECT refund_account_status, refund_account_checked_on, refund_account_note"
                " FROM company_bank_accounts WHERE id = :a"
            ),
            {"a": account},
        )
        assert row.one() == ("none", None, None)

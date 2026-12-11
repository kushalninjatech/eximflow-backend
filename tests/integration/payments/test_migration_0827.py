"""Migration 0845 (#868, spec id 0827): scrip sale columns, CHECKs, indexes and the receipts
table with forced RLS arrive; transfers recorded before it become `not_tracked` even under
forced RLS; the downgrade removes exactly that."""

from __future__ import annotations

import asyncio
import uuid
from typing import Any

from alembic import command
from alembic.config import Config
from alembic.script import ScriptDirectory
from pydantic import SecretStr
from sqlalchemy import text
from sqlalchemy.ext.asyncio import create_async_engine

from tests.integration.test_migrations import ROOT, empty_db

__all__ = ["empty_db"]

SCRIPT = ScriptDirectory.from_config(Config(str(ROOT / "alembic.ini")))
REVISION = "0845"
PARENT = SCRIPT.get_revision(REVISION).down_revision
COLUMNS = {"buyer_party_id", "payment_due_on", "received_amount", "payment_status"}
CHECKS = {
    "ck_scrip_movements_payment_status_valid",
    "ck_scrip_movements_sale_payment_complete",
    "ck_scrip_movements_utilise_has_no_sale",
    "ck_scrip_movements_received_within_price",
}


async def _run(dsn: str, sql: str, tenant: uuid.UUID | None = None) -> list[Any]:
    engine = create_async_engine(dsn)
    try:
        async with engine.begin() as conn:
            await conn.execute(text(f"SET LOCAL app.tenant_id = '{tenant or uuid.uuid4()}'"))
            result = await conn.execute(text(sql))
            return list(result.all()) if result.returns_rows else []
    finally:
        await engine.dispose()


def _q(url: str, sql: str, tenant: uuid.UUID | None = None) -> list[Any]:
    return asyncio.run(_run(url, sql, tenant))


def _columns(url: str) -> set[str]:
    rows = _q(
        url,
        "SELECT column_name FROM information_schema.columns WHERE table_name = 'scrip_movements'",
    )
    return {str(r[0]) for r in rows} & COLUMNS


def _checks(url: str) -> set[str]:
    rows = _q(
        url,
        "SELECT conname FROM pg_constraint WHERE conrelid = CAST('scrip_movements' AS regclass)",
    )
    return {str(r[0]) for r in rows} & CHECKS


def _rls(url: str) -> tuple[bool, bool, bool] | None:
    rows = _q(
        url,
        "SELECT c.relrowsecurity, c.relforcerowsecurity,"
        " EXISTS (SELECT 1 FROM pg_policies p WHERE p.tablename = c.relname"
        " AND p.policyname = 'tenant_isolation')"
        " FROM pg_class c WHERE c.relname = 'scrip_sale_receipts' AND c.relkind = 'r'",
    )
    return (bool(rows[0][0]), bool(rows[0][1]), bool(rows[0][2])) if rows else None


def test_round_trip_and_backfill(empty_db: Config) -> None:
    dsn = empty_db.attributes["dsn"]
    assert isinstance(dsn, SecretStr)
    url = dsn.get_secret_value()
    assert PARENT is not None
    command.upgrade(empty_db, PARENT)
    assert not _columns(url)
    assert _rls(url) is None

    # A transfer and a utilisation recorded by #315, under forced RLS.
    tenant, scrip = uuid.uuid4(), uuid.uuid4()
    sold, used = uuid.uuid4(), uuid.uuid4()
    _q(
        url,
        "INSERT INTO tenants (id, name, slug, status, home_cell, country, base_currency,"
        " timezone, locale, fiscal_year_start_month, trade_roles, signatories) VALUES"
        f" ('{tenant}', 'syn-in', 'syn-in-{tenant.hex[-6:]}', 'active', 'it-1', 'IN', 'INR',"
        " 'UTC', 'en', 4, ARRAY['trader'], CAST('[]' AS jsonb))",
        tenant,
    )
    _q(
        url,
        "INSERT INTO scrips (id, tenant_id, number, pack_code, programme_code, currency,"
        " face_value, issued_on, expires_on, utilised_amount, transferred_amount, balance_amount,"
        " status, version) VALUES"
        f" ('{scrip}', '{tenant}', 'SYN-1', 'IN', 'RODTEP', 'INR', 1000, '2026-11-01',"
        " '2028-11-01', 100, 200, 700, 'partly_used', 1)",
        tenant,
    )
    _q(
        url,
        'INSERT INTO scrip_movements (id, tenant_id, scrip_id, kind, amount, "on", counterparty,'
        f" price) VALUES ('{sold}', '{tenant}', '{scrip}', 'transfer', 200, '2026-11-05',"
        " 'Synthetic Imports LLP', 190)",
        tenant,
    )
    _q(
        url,
        'INSERT INTO scrip_movements (id, tenant_id, scrip_id, kind, amount, "on", reference)'
        f" VALUES ('{used}', '{tenant}', '{scrip}', 'utilise', 100, '2026-11-06', 'BOE-1')",
        tenant,
    )
    command.upgrade(empty_db, REVISION)
    assert _columns(url) == COLUMNS
    assert _checks(url) == CHECKS
    assert _rls(url) == (True, True, True)
    rows = _q(
        url,
        "SELECT id, payment_status, payment_due_on, received_amount FROM scrip_movements",
        tenant,
    )
    by_id = {r[0]: r for r in rows}
    assert by_id[sold][1] == "not_tracked"
    assert by_id[sold][2] is None
    assert by_id[used][1] is None
    assert by_id[used][3] == 0
    # Still forced after the backfill.
    forced = _q(url, "SELECT relforcerowsecurity FROM pg_class WHERE relname = 'scrip_movements'")
    assert forced[0][0] is True

    command.downgrade(empty_db, PARENT)
    assert not _columns(url)
    assert not _checks(url)
    assert _rls(url) is None
    command.upgrade(empty_db, "head")
    assert _columns(url) == COLUMNS
    assert _rls(url) == (True, True, True)

"""Migration 0851 (#260): `commission_accruals` arrives with forced RLS and the tenant policy, the
constraints that keep money, status and the payment link honest exist (one accrual per source
event), `outgoing_payments` gains its nullable `purpose` with a CHECK, and the downgrade removes
all of it and upgrades again."""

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
PARENT = SCRIPT.get_revision("0851").down_revision
TABLE = "commission_accruals"


async def _run(dsn: str, sql: str) -> list[Any]:
    engine = create_async_engine(dsn)
    try:
        async with engine.begin() as conn:
            await conn.execute(text(f"SET LOCAL app.tenant_id = '{uuid.uuid4()}'"))
            result = await conn.execute(text(sql))
            return list(result.all()) if result.returns_rows else []
    finally:
        await engine.dispose()


def _rows(url: str, sql: str) -> list[Any]:
    return asyncio.run(_run(url, sql))


def _tables(url: str) -> dict[str, tuple[bool, bool, bool]]:
    rows = _rows(
        url,
        "SELECT c.relname, c.relrowsecurity, c.relforcerowsecurity,"
        " EXISTS (SELECT 1 FROM pg_policies p WHERE p.tablename = c.relname"
        " AND p.policyname = 'tenant_isolation')"
        " FROM pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace"
        " WHERE n.nspname = 'public' AND c.relkind = 'r'",
    )
    return {str(r[0]): (bool(r[1]), bool(r[2]), bool(r[3])) for r in rows}


def _purpose_column(url: str) -> list[Any]:
    return _rows(
        url,
        "SELECT is_nullable FROM information_schema.columns"
        " WHERE table_name = 'outgoing_payments' AND column_name = 'purpose'",
    )


def test_migration_0851_upgrades_and_downgrades_cleanly(empty_db: Config) -> None:
    dsn = empty_db.attributes["dsn"]
    assert isinstance(dsn, SecretStr)
    url = dsn.get_secret_value()
    assert PARENT is not None
    command.upgrade(empty_db, PARENT)
    assert TABLE not in _tables(url)
    assert _purpose_column(url) == []

    command.upgrade(empty_db, "0851")
    assert _tables(url)[TABLE] == (True, True, True)
    assert [str(r[0]) for r in _purpose_column(url)] == ["YES"]

    command.downgrade(empty_db, PARENT)
    assert TABLE not in _tables(url)
    assert _purpose_column(url) == []

    command.upgrade(empty_db, "head")
    assert _tables(url)[TABLE] == (True, True, True)
    assert [str(r[0]) for r in _purpose_column(url)] == ["YES"]


def test_migration_0851_has_the_constraints_the_service_relies_on(empty_db: Config) -> None:
    dsn = empty_db.attributes["dsn"]
    assert isinstance(dsn, SecretStr)
    url = dsn.get_secret_value()
    command.upgrade(empty_db, "0851")
    constraints = {
        str(r[0])
        for r in _rows(
            url,
            "SELECT conname FROM pg_constraint WHERE conrelid IN"
            " ('commission_accruals'::regclass, 'outgoing_payments'::regclass)",
        )
    }
    assert {
        "ck_commission_accruals_status_valid",
        "ck_commission_accruals_currency_format",
        "ck_commission_accruals_payment_when_settling",
        "fk_commission_accruals_agreement_id_commission_agreements",
        "fk_commission_accruals_agent_id_parties",
        "fk_commission_accruals_sales_order_id_sales_orders",
        "fk_commission_accruals_invoice_id_invoices",
        "fk_commission_accruals_outgoing_payment_id_outgoing_payments",
        "ck_outgoing_payments_purpose_valid",
    } <= constraints
    unique = _rows(
        url,
        "SELECT indexdef FROM pg_indexes WHERE indexname = 'uq_commission_accruals_source'",
    )
    assert len(unique) == 1
    assert "UNIQUE" in str(unique[0][0])
    assert "agreement_id, source_event, source_ref" in str(unique[0][0])

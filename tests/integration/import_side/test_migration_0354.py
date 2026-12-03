"""Migration 0354 (ADR 0283): the three import-side tables arrive with forced RLS and the tenant
policy, their check constraints and unique indexes, the contract's column types and defaults; the
downgrade removes them and the upgrade runs again cleanly."""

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
PARENT = SCRIPT.get_revision("0354").down_revision
NEW_TABLES = {"shipment_pre_alerts", "advance_filings", "customs_duty_lines"}
CHECKS = {
    "shipment_pre_alerts": {"ck_shipment_pre_alerts_documents_array"},
    "advance_filings": {
        "ck_advance_filings_filer_valid",
        "ck_advance_filings_status_valid",
        "ck_advance_filings_fact_status_valid",
    },
    "customs_duty_lines": {
        "ck_customs_duty_lines_source_valid",
        "ck_customs_duty_lines_fact_status_valid",
        "ck_customs_duty_lines_currency_iso",
        "ck_customs_duty_lines_position_positive",
        "ck_customs_duty_lines_base_not_negative",
        "ck_customs_duty_lines_amount_not_negative",
        "ck_customs_duty_lines_rate_not_negative",
    },
}


async def _run(dsn: str, sql: str) -> list[Any]:
    engine = create_async_engine(dsn)
    try:
        async with engine.begin() as conn:
            await conn.execute(text(f"SET LOCAL app.tenant_id = '{uuid.uuid4()}'"))
            result = await conn.execute(text(sql))
            return list(result.all()) if result.returns_rows else []
    finally:
        await engine.dispose()


def _rls(url: str) -> dict[str, tuple[bool, bool, bool]]:
    rows = asyncio.run(
        _run(
            url,
            "SELECT c.relname, c.relrowsecurity, c.relforcerowsecurity,"
            " EXISTS (SELECT 1 FROM pg_policies p WHERE p.tablename = c.relname"
            " AND p.policyname = 'tenant_isolation')"
            " FROM pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace"
            " WHERE n.nspname = 'public' AND c.relkind = 'r'",
        )
    )
    return {str(r[0]): (bool(r[1]), bool(r[2]), bool(r[3])) for r in rows}


def _checks(url: str, table: str) -> dict[str, str]:
    rows = asyncio.run(
        _run(
            url,
            "SELECT conname, pg_get_constraintdef(oid) FROM pg_constraint"
            f" WHERE conrelid = CAST('{table}' AS regclass) AND contype = 'c'",
        )
    )
    return {str(r[0]): str(r[1]) for r in rows}


def _indexes(url: str, table: str) -> dict[str, str]:
    rows = asyncio.run(
        _run(url, f"SELECT indexname, indexdef FROM pg_indexes WHERE tablename = '{table}'")
    )
    return {str(r[0]): str(r[1]) for r in rows}


def _columns(url: str, table: str) -> dict[str, tuple[str, bool, str | None]]:
    rows = asyncio.run(
        _run(
            url,
            "SELECT a.attname, format_type(a.atttypid, a.atttypmod), a.attnotnull,"
            " pg_get_expr(d.adbin, d.adrelid)"
            " FROM pg_attribute a LEFT JOIN pg_attrdef d"
            " ON d.adrelid = a.attrelid AND d.adnum = a.attnum"
            f" WHERE a.attrelid = CAST('{table}' AS regclass) AND a.attnum > 0"
            " AND NOT a.attisdropped",
        )
    )
    return {str(r[0]): (str(r[1]), bool(r[2]), None if r[3] is None else str(r[3])) for r in rows}


def _foreign_keys(url: str, table: str) -> dict[str, tuple[str, str]]:
    """column -> (referenced table, on delete action code)."""
    rows = asyncio.run(
        _run(
            url,
            "SELECT a.attname, c.confrelid::regclass::text, c.confdeltype::text"
            " FROM pg_constraint c JOIN pg_attribute a"
            " ON a.attrelid = c.conrelid AND a.attnum = c.conkey[1]"
            f" WHERE c.conrelid = CAST('{table}' AS regclass) AND c.contype = 'f'",
        )
    )
    return {str(r[0]): (str(r[1]), str(r[2])) for r in rows}


def _assert_contract(url: str) -> None:
    rls = _rls(url)
    for table in NEW_TABLES:
        assert rls[table] == (True, True, True), table
        assert set(_checks(url, table)) == CHECKS[table], table

    filing_checks = _checks(url, "advance_filings")
    assert "'pending'" in filing_checks["ck_advance_filings_status_valid"]
    assert "'late'" in filing_checks["ck_advance_filings_status_valid"]
    assert "'house_filer'" in filing_checks["ck_advance_filings_filer_valid"]
    assert "'to_verify'" in filing_checks["ck_advance_filings_fact_status_valid"]
    duty_checks = _checks(url, "customs_duty_lines")
    assert "'entered'" in duty_checks["ck_customs_duty_lines_source_valid"]

    live = _indexes(url, "advance_filings")["uq_advance_filings_live"]
    assert "UNIQUE" in live
    assert "(tenant_id, shipment_id, code, variant)" in live
    assert "WHERE (archived_at IS NULL)" in live
    levy = _indexes(url, "customs_duty_lines")["uq_customs_duty_lines_levy"]
    assert "UNIQUE" in levy
    assert "(tenant_id, declaration_line_id, levy_code)" in levy

    duty = _columns(url, "customs_duty_lines")
    assert duty["rate"] == ("numeric(9,4)", False, None)
    assert duty["base_amount"][:2] == ("numeric(18,4)", True)
    assert duty["amount"][:2] == ("numeric(18,4)", True)
    assert duty["currency"][:2] == ("character(3)", True)
    assert duty["position"][:2] == ("smallint", True)
    assert duty["recoverable"][:2] == ("boolean", False)
    filings = _columns(url, "advance_filings")
    assert filings["status"] == ("character varying(16)", True, "'pending'::character varying")
    assert filings["variant"] == ("character varying(32)", True, "'default'::character varying")
    assert filings["version"][:2] == ("integer", True)
    assert filings["due_at"][:2] == ("timestamp with time zone", False)
    pre_alerts = _columns(url, "shipment_pre_alerts")
    assert pre_alerts["documents"] == ("jsonb", True, "'[]'::jsonb")
    assert pre_alerts["received_at"][:2] == ("timestamp with time zone", True)

    # r = RESTRICT, c = CASCADE
    assert _foreign_keys(url, "shipment_pre_alerts") == {
        "shipment_id": ("shipments", "r"),
        "from_party_id": ("parties", "r"),
    }
    assert _foreign_keys(url, "advance_filings") == {
        "shipment_id": ("shipments", "r"),
        "filer_party_id": ("parties", "r"),
    }
    assert _foreign_keys(url, "customs_duty_lines") == {
        "declaration_line_id": ("customs_declaration_lines", "c"),
    }


def test_migration_0354_upgrades_and_downgrades_cleanly(empty_db: Config) -> None:
    dsn = empty_db.attributes["dsn"]
    assert isinstance(dsn, SecretStr)
    url = dsn.get_secret_value()
    assert PARENT is not None
    command.upgrade(empty_db, PARENT)
    assert not NEW_TABLES & set(_rls(url))

    command.upgrade(empty_db, "0354")
    _assert_contract(url)

    command.downgrade(empty_db, PARENT)
    assert not NEW_TABLES & set(_rls(url))

    command.upgrade(empty_db, "head")
    _assert_contract(url)

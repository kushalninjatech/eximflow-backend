"""Migration 0524 (ADR 0391): the two bank-facility tables arrive with forced RLS and the tenant
policy, the facility gets its legal-entity trigger, the constraints that keep money and dates
honest exist, and the downgrade removes the tables and the trigger and upgrades again."""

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
PARENT = SCRIPT.get_revision("0524").down_revision
NEW_TABLES = {"bank_facilities", "facility_drawdowns"}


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


def _names(url: str, sql: str) -> set[str]:
    return {str(r[0]) for r in asyncio.run(_run(url, sql))}


def test_migration_0524_upgrades_and_downgrades_cleanly(empty_db: Config) -> None:
    dsn = empty_db.attributes["dsn"]
    assert isinstance(dsn, SecretStr)
    url = dsn.get_secret_value()
    assert PARENT is not None
    command.upgrade(empty_db, PARENT)
    assert not NEW_TABLES & set(_rls(url))

    command.upgrade(empty_db, "0524")
    rls = _rls(url)
    for table in NEW_TABLES:
        assert rls[table] == (True, True, True), table
    checks = _names(
        url,
        "SELECT conname FROM pg_constraint WHERE conrelid IN"
        " (CAST('bank_facilities' AS regclass), CAST('facility_drawdowns' AS regclass))",
    )
    assert {
        "ck_bank_facilities_kind_valid",
        "ck_bank_facilities_limit_positive",
        "ck_bank_facilities_currency_format",
        "ck_bank_facilities_tenor_positive",
        "ck_bank_facilities_rate_range",
        "fk_bank_facilities_bank_id_parties",
        "fk_bank_facilities_entity_id_legal_entities",
        "ck_facility_drawdowns_status_valid",
        "ck_facility_drawdowns_amount_positive",
        "ck_facility_drawdowns_due_not_before_drawn",
        "ck_facility_drawdowns_repaid_has_date",
        "fk_facility_drawdowns_facility_id_bank_facilities",
        "fk_facility_drawdowns_shipment_id_shipments",
        "fk_facility_drawdowns_bank_submission_id_bank_submissions",
    } <= checks
    triggers = _names(
        url, "SELECT tgname FROM pg_trigger WHERE tgrelid = CAST('bank_facilities' AS regclass)"
    )
    assert "trg_bank_facilities_entity" in triggers

    command.downgrade(empty_db, PARENT)
    assert not NEW_TABLES & set(_rls(url))

    command.upgrade(empty_db, "head")
    assert set(_rls(url)) >= NEW_TABLES

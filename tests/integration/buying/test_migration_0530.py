"""Migration 0530 (#301): the job work tables arrive with forced RLS and the tenant policy; lots,
stock movements, service-bill lines and bill allocations accept the job-work values and the
subject CHECKs `job_work_order`, extending what other migrations left (values another branch added
survive); the downgrade removes only what it added and keeps stock."""

from __future__ import annotations

import asyncio
import re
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
PARENT = str(SCRIPT.get_revision("0530").down_revision)
SUBJECT_TABLES = (
    "comments",
    "file_links",
    "interactions",
    "outbound_messages",
    "message_templates",
    "desk_cases",
)
# (table, column) -> the value 0530 adds.
WIDENED = {
    ("lots", "source"): "job_work",
    ("stock_movements", "kind"): "issue_job_work",
    ("vendor_bill_lines", "cost_category"): "processing",
    ("vendor_bill_allocations", "subject_type"): "job_work_order",
    **{(t, "subject_type"): "job_work_order" for t in SUBJECT_TABLES},
}
NEW_TABLES = {
    "job_work_orders",
    "job_work_issues",
    "job_work_receipts",
    "job_work_receipt_lines",
    "job_work_consumptions",
    "job_work_order_bills",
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


def _definition(url: str, table: str, column: str) -> str:
    [(definition,)] = asyncio.run(
        _run(
            url,
            "SELECT pg_get_constraintdef(oid) FROM pg_constraint"
            f" WHERE conname = 'ck_{table}_{column}_valid'"
            f" AND conrelid = CAST('{table}' AS regclass)",
        )
    )
    return str(definition)


def _values(url: str, table: str, column: str) -> set[str]:
    return set(re.findall(r"'([^']+)'", _definition(url, table, column)))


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


def _url(empty_db: Config) -> str:
    dsn = empty_db.attributes["dsn"]
    assert isinstance(dsn, SecretStr)
    return dsn.get_secret_value()


def test_migration_0530_upgrades_and_downgrades_cleanly(empty_db: Config) -> None:
    url = _url(empty_db)
    assert PARENT == "0582"
    command.upgrade(empty_db, PARENT)
    # Another branch added a value to the movement kinds from the same parent.
    kinds = _values(url, "stock_movements", "kind") | {"other_kind"}
    listed = ", ".join(f"'{v}'" for v in sorted(kinds))
    asyncio.run(
        _run(url, "ALTER TABLE stock_movements DROP CONSTRAINT ck_stock_movements_kind_valid")
    )
    asyncio.run(
        _run(
            url,
            "ALTER TABLE stock_movements ADD CONSTRAINT ck_stock_movements_kind_valid"
            f" CHECK (kind IN ({listed}))",
        )
    )
    before = {key: _values(url, *key) for key in WIDENED}
    for key, value in WIDENED.items():
        assert value not in before[key], key
    assert "other_kind" in before[("stock_movements", "kind")]
    assert not NEW_TABLES & set(_rls(url))

    command.upgrade(empty_db, "0530")
    for key, value in WIDENED.items():
        assert _values(url, *key) == before[key] | {value}, key
    assert "IS NULL" in _definition(url, "vendor_bill_lines", "cost_category")
    assert "IS NULL" in _definition(url, "message_templates", "subject_type")
    rls = _rls(url)
    for table in NEW_TABLES:
        assert rls[table] == (True, True, True), table

    command.downgrade(empty_db, PARENT)
    for key in WIDENED:
        assert _values(url, *key) == before[key], key
    assert not NEW_TABLES & set(_rls(url))

    command.upgrade(empty_db, "head")
    assert set(_rls(url)) >= NEW_TABLES


def test_migration_0530_tables_have_the_checks_the_service_relies_on(empty_db: Config) -> None:
    """The CHECKs, keys and the entity trigger hold in the database, not just in the service."""
    url = _url(empty_db)
    command.upgrade(empty_db, "0530")
    constraints = {
        str(r[0])
        for r in asyncio.run(
            _run(
                url,
                "SELECT conname FROM pg_constraint WHERE conrelid IN ("
                + ", ".join(f"'{t}'::regclass" for t in sorted(NEW_TABLES))
                + ")",
            )
        )
    }
    assert {
        "ck_job_work_orders_status_valid",
        "ck_job_work_orders_charge_basis_valid",
        "ck_job_work_orders_allowed_loss_range",
        "ck_job_work_orders_charge_has_basis",
        "ck_job_work_orders_charge_has_currency",
        "ck_job_work_orders_cancelled_has_reason",
        "ck_job_work_issues_goods_class_valid",
        "ck_job_work_issues_lot_quantity",
        "ck_job_work_issues_due_back_after_issue",
        "ck_job_work_receipt_lines_kind_valid",
        "ck_job_work_consumptions_issue_quantities_positive",
        "fk_job_work_orders_job_worker_id_parties",
        "fk_job_work_orders_entity_id_legal_entities",
        "fk_job_work_issues_lot_id_lots",
        "fk_job_work_issues_stock_movement_id_stock_movements",
        "fk_job_work_consumptions_issue_id_job_work_issues",
        "fk_job_work_order_bills_vendor_bill_id_vendor_bills",
        "uq_job_work_receipt_lines_line_no",
        "uq_job_work_order_bills_link",
    } <= constraints
    triggers = asyncio.run(
        _run(url, "SELECT tgname FROM pg_trigger WHERE tgrelid = 'job_work_orders'::regclass")
    )
    assert "trg_job_work_orders_entity" in {str(r[0]) for r in triggers}

"""Migration 0523 (#235): `supplier_rfqs` and `supplier_rfq_quotes` arrive with forced RLS and the tenant
policy, `supplier_rfq` is added to the subject CHECKs other migrations left (values another branch added
survive), and the downgrade removes only what it added (and the supplier RFQ rows it drops)."""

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
PARENT = SCRIPT.get_revision("0523").down_revision
OURS = {"supplier_rfq"}
SUBJECT_TABLES = (
    "comments",
    "file_links",
    "interactions",
    "outbound_messages",
    "message_templates",
    "desk_cases",
)
NEW_TABLES = {"supplier_rfqs", "supplier_rfq_quotes"}


async def _run(dsn: str, sql: str) -> list[Any]:
    engine = create_async_engine(dsn)
    try:
        async with engine.begin() as conn:
            await conn.execute(text(f"SET LOCAL app.tenant_id = '{uuid.uuid4()}'"))
            result = await conn.execute(text(sql))
            return list(result.all()) if result.returns_rows else []
    finally:
        await engine.dispose()


def _definition(url: str, table: str) -> str:
    [(definition,)] = asyncio.run(
        _run(
            url,
            "SELECT pg_get_constraintdef(oid) FROM pg_constraint"
            f" WHERE conname = 'ck_{table}_subject_type_valid'"
            f" AND conrelid = CAST('{table}' AS regclass)",
        )
    )
    return str(definition)


def _values(url: str, table: str) -> set[str]:
    return set(re.findall(r"'([^']+)'", _definition(url, table)))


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


def test_migration_0523_upgrades_and_downgrades_cleanly(empty_db: Config) -> None:
    dsn = empty_db.attributes["dsn"]
    assert isinstance(dsn, SecretStr)
    url = dsn.get_secret_value()
    assert PARENT is not None
    command.upgrade(empty_db, PARENT)
    # Another branch added a record kind to comments from the same parent.
    allowed = ", ".join(f"'{v}'" for v in sorted(_values(url, "comments") | {"other_kind"}))
    asyncio.run(_run(url, "ALTER TABLE comments DROP CONSTRAINT ck_comments_subject_type_valid"))
    asyncio.run(
        _run(
            url,
            "ALTER TABLE comments ADD CONSTRAINT ck_comments_subject_type_valid"
            f" CHECK (subject_type IN ({allowed}))",
        )
    )
    before = {t: _values(url, t) for t in SUBJECT_TABLES}
    assert "other_kind" in before["comments"]
    assert not any(OURS & v for v in before.values())
    assert not NEW_TABLES & set(_rls(url))

    command.upgrade(empty_db, "0523")
    for table in SUBJECT_TABLES:
        assert _values(url, table) == before[table] | OURS, table
    assert "IS NULL" in _definition(url, "message_templates")
    rls = _rls(url)
    for table in NEW_TABLES:
        assert rls[table] == (True, True, True), table

    command.downgrade(empty_db, PARENT)
    for table in SUBJECT_TABLES:
        assert _values(url, table) == before[table], table
    assert not NEW_TABLES & set(_rls(url))

    command.upgrade(empty_db, "head")
    assert set(_rls(url)) >= NEW_TABLES


def test_migration_0523_tables_have_the_checks_the_service_relies_on(empty_db: Config) -> None:
    """The CHECKs and the entity trigger hold in the database, not just in the service."""
    dsn = empty_db.attributes["dsn"]
    assert isinstance(dsn, SecretStr)
    url = dsn.get_secret_value()
    command.upgrade(empty_db, "0523")
    constraints = {
        str(r[0])
        for r in asyncio.run(
            _run(
                url,
                "SELECT conname FROM pg_constraint WHERE conrelid IN"
                " ('supplier_rfqs'::regclass, 'supplier_rfq_quotes'::regclass)",
            )
        )
    }
    assert {
        "ck_supplier_rfqs_status_valid",
        "ck_supplier_rfqs_quantity_positive",
        "ck_supplier_rfqs_has_supplier",
        "ck_supplier_rfqs_cancelled_has_reason",
        "ck_supplier_rfqs_awarded_has_quote",
        "ck_supplier_rfq_quotes_unit_price_positive",
        "ck_supplier_rfq_quotes_currency_format",
        "ck_supplier_rfq_quotes_incoterm_valid",
        "uq_supplier_rfq_quotes_supplier",
        "fk_supplier_rfqs_awarded_quote_id_supplier_rfq_quotes",
        "fk_supplier_rfqs_purchase_order_id_purchase_orders",
        "fk_supplier_rfqs_entity_id_legal_entities",
    } <= constraints
    triggers = asyncio.run(
        _run(url, "SELECT tgname FROM pg_trigger WHERE tgrelid = 'supplier_rfqs'::regclass")
    )
    assert "trg_supplier_rfqs_entity" in {str(r[0]) for r in triggers}

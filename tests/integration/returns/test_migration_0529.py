"""Migration 0529 (#294): `returns` and `return_lines` arrive with forced RLS and the tenant policy,
`shipments.reimport_of` is added, `return` is added to the subject CHECKs other migrations left (values
another branch added survive), and the downgrade removes only what it added."""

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
PARENT = SCRIPT.get_revision("0529").down_revision
OURS = {"return"}
SUBJECT_TABLES = (
    "comments",
    "file_links",
    "interactions",
    "outbound_messages",
    "message_templates",
    "desk_cases",
)
NEW_TABLES = {"returns", "return_lines"}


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


def _columns(url: str, table: str) -> set[str]:
    rows = asyncio.run(
        _run(
            url,
            "SELECT column_name FROM information_schema.columns"
            f" WHERE table_schema = 'public' AND table_name = '{table}'",
        )
    )
    return {str(r[0]) for r in rows}


def test_migration_0529_upgrades_and_downgrades_cleanly(empty_db: Config) -> None:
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
    assert "reimport_of" not in _columns(url, "shipments")

    command.upgrade(empty_db, "0529")
    for table in SUBJECT_TABLES:
        assert _values(url, table) == before[table] | OURS, table
    assert "IS NULL" in _definition(url, "message_templates")
    rls = _rls(url)
    for table in NEW_TABLES:
        assert rls[table] == (True, True, True), table
    assert "reimport_of" in _columns(url, "shipments")

    command.downgrade(empty_db, PARENT)
    for table in SUBJECT_TABLES:
        assert _values(url, table) == before[table], table
    assert not NEW_TABLES & set(_rls(url))
    assert "reimport_of" not in _columns(url, "shipments")

    command.upgrade(empty_db, "head")
    assert set(_rls(url)) >= NEW_TABLES


def test_migration_0529_tables_have_the_checks_the_service_relies_on(empty_db: Config) -> None:
    """The CHECKs, keys and the entity trigger hold in the database, not just in the service."""
    dsn = empty_db.attributes["dsn"]
    assert isinstance(dsn, SecretStr)
    url = dsn.get_secret_value()
    command.upgrade(empty_db, "0529")
    constraints = {
        str(r[0])
        for r in asyncio.run(
            _run(
                url,
                "SELECT conname FROM pg_constraint WHERE conrelid IN"
                " ('returns'::regclass, 'return_lines'::regclass)",
            )
        )
    }
    assert {
        "ck_returns_status_valid",
        "ck_returns_resolution_valid",
        "ck_returns_cancelled_has_reason",
        "ck_returns_note_for_credit_note",
        "ck_returns_reimport_when_physical",
        "ck_return_lines_reason_valid",
        "ck_return_lines_quantity_positive",
        "fk_returns_shipment_id_shipments",
        "fk_returns_invoice_note_id_invoice_notes",
        "fk_returns_reimport_shipment_id_shipments",
        "fk_returns_entity_id_legal_entities",
        "fk_return_lines_shipment_line_id_shipment_lines",
        "fk_return_lines_product_id_products",
    } <= constraints
    triggers = asyncio.run(
        _run(url, "SELECT tgname FROM pg_trigger WHERE tgrelid = 'returns'::regclass")
    )
    assert "trg_returns_entity" in {str(r[0]) for r in triggers}

"""Migration 0072 composes with other branches: the sample subject and the LC_TERMS document type
are added to what the database allows, values another branch added from the same parent survive,
and a downgrade removes exactly its own (with the rows that needed them)."""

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

# 0072's parent wherever the chain puts it (it was re-chained at integration).
PARENT = (
    ScriptDirectory.from_config(Config(str(ROOT / "alembic.ini")))
    .get_revision("0072")
    .down_revision
)
SUBJECT_CHECKS = (
    "comments",
    "file_links",
    "interactions",
    "outbound_messages",
    "message_templates",
)
TYPE_CHECKS = ("generated_documents", "document_templates")
TABLES = (
    "samples",
    "sample_lines",
    "buyer_purchase_orders",
    "buyer_po_lines",
    "buyer_po_differences",
    "lc_terms_sheets",
)


async def _run(dsn: str, sql: str, **params: Any) -> list[Any]:
    engine = create_async_engine(dsn)
    try:
        async with engine.begin() as conn:
            await conn.execute(text(f"SET LOCAL app.tenant_id = '{uuid.uuid4()}'"))
            result = await conn.execute(text(sql), params)
            return list(result.all()) if result.returns_rows else []
    finally:
        await engine.dispose()


def _values(url: str, table: str, column: str) -> set[str]:
    [(definition,)] = asyncio.run(
        _run(
            url,
            "SELECT pg_get_constraintdef(oid) FROM pg_constraint"
            " WHERE conname = :n AND conrelid = CAST(:t AS regclass)",
            n=f"ck_{table}_{column}_valid",
            t=table,
        )
    )
    return set(re.findall(r"'([^']+)'", str(definition)))


def _replace(url: str, table: str, column: str, values: set[str], *, nullable: bool) -> None:
    name = f"ck_{table}_{column}_valid"
    allowed = ", ".join(f"'{v}'" for v in sorted(values))
    expr = f"{column} IN ({allowed})"
    if nullable:
        expr = f"{column} IS NULL OR {expr}"
    asyncio.run(_run(url, f"ALTER TABLE {table} DROP CONSTRAINT {name}"))
    asyncio.run(_run(url, f"ALTER TABLE {table} ADD CONSTRAINT {name} CHECK ({expr})"))


def _exists(url: str, table: str) -> bool:
    [(found,)] = asyncio.run(_run(url, "SELECT to_regclass(:t) IS NOT NULL", t=table))
    return bool(found)


def _forced(url: str, table: str) -> bool:
    [(forced,)] = asyncio.run(
        _run(
            url,
            "SELECT relforcerowsecurity FROM pg_class WHERE oid = CAST(:t AS regclass)",
            t=table,
        )
    )
    return bool(forced)


def test_checks_extend_the_live_values_and_the_downgrade_removes_only_ours(
    empty_db: Config,
) -> None:
    dsn = empty_db.attributes["dsn"]
    assert isinstance(dsn, SecretStr)
    url = dsn.get_secret_value()
    command.upgrade(empty_db, PARENT)
    # Another branch added values from the same parent: a subject kind and a document type.
    for table in SUBJECT_CHECKS:
        live = _values(url, table, "subject_type")
        _replace(
            url, table, "subject_type", live | {"warehouse"}, nullable=table == "message_templates"
        )
    for table in TYPE_CHECKS:
        live = _values(url, table, "document_type_code")
        _replace(url, table, "document_type_code", live | {"COA_GEN"}, nullable=False)
    before = {
        **{(t, "subject_type"): _values(url, t, "subject_type") for t in SUBJECT_CHECKS},
        **{(t, "document_type_code"): _values(url, t, "document_type_code") for t in TYPE_CHECKS},
    }

    command.upgrade(empty_db, "0072")
    for table in SUBJECT_CHECKS:
        assert _values(url, table, "subject_type") == before[(table, "subject_type")] | {"sample"}
    for table in TYPE_CHECKS:
        assert _values(url, table, "document_type_code") == before[
            (table, "document_type_code")
        ] | {"LC_TERMS"}
    [(name,)] = asyncio.run(_run(url, "SELECT name FROM document_types WHERE code = 'LC_TERMS'"))
    assert name == "LC terms sheet"
    for table in TABLES:
        assert _exists(url, table), table
        assert _forced(url, table), table

    command.downgrade(empty_db, PARENT)
    for key, values in before.items():
        assert _values(url, *key) == values, key
    for table in TABLES:
        assert not _exists(url, table), table
    assert asyncio.run(_run(url, "SELECT code FROM document_types WHERE code = 'LC_TERMS'")) == []
    command.upgrade(empty_db, "head")

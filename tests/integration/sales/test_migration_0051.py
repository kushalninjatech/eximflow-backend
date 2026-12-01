"""Migration 0051 composes with other branches: QUOTATION and SUPPLIER_PO are added to the
document-type CHECKs the database allows now, values another branch added survive, and the
downgrade removes exactly its own (ADR 0089)."""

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

PARENT = (
    ScriptDirectory.from_config(Config(str(ROOT / "alembic.ini")))
    .get_revision("0051")
    .down_revision
)
OURS = {"QUOTATION", "SUPPLIER_PO"}
TABLES = ("generated_documents", "document_templates")


async def _run(dsn: str, sql: str, **params: Any) -> list[Any]:
    engine = create_async_engine(dsn)
    try:
        async with engine.begin() as conn:
            await conn.execute(text(f"SET LOCAL app.tenant_id = '{uuid.uuid4()}'"))
            result = await conn.execute(text(sql), params)
            return list(result.all()) if result.returns_rows else []
    finally:
        await engine.dispose()


def _definition(url: str, table: str, name: str) -> str:
    [(definition,)] = asyncio.run(
        _run(
            url,
            "SELECT pg_get_constraintdef(oid) FROM pg_constraint"
            " WHERE conname = :n AND conrelid = CAST(:t AS regclass)",
            n=name,
            t=table,
        )
    )
    return str(definition)


def _types(url: str, table: str) -> set[str]:
    return set(
        re.findall(r"'([^']+)'", _definition(url, table, f"ck_{table}_document_type_code_valid"))
    )


def _columns(url: str, table: str) -> set[str]:
    rows = asyncio.run(
        _run(
            url, "SELECT column_name FROM information_schema.columns WHERE table_name = :t", t=table
        )
    )
    return {str(r[0]) for r in rows}


def test_types_extend_the_live_checks_and_the_downgrade_removes_only_ours(
    empty_db: Config,
) -> None:
    dsn = empty_db.attributes["dsn"]
    assert isinstance(dsn, SecretStr)
    url = dsn.get_secret_value()
    command.upgrade(empty_db, str(PARENT))
    # Another branch added a type from the same parent.
    for table in TABLES:
        allowed = ", ".join(f"'{v}'" for v in sorted(_types(url, table) | {"BL_DRAFT"}))
        name = f"ck_{table}_document_type_code_valid"
        asyncio.run(_run(url, f"ALTER TABLE {table} DROP CONSTRAINT {name}"))
        asyncio.run(
            _run(
                url,
                f"ALTER TABLE {table} ADD CONSTRAINT {name}"
                f" CHECK (document_type_code IN ({allowed}))",
            )
        )
    before = {table: _types(url, table) for table in TABLES}
    assert all("DRAFT" in values and "BL_DRAFT" in values for values in before.values())

    command.upgrade(empty_db, "0051")
    for table in TABLES:
        assert _types(url, table) == before[table] | OURS, table
    assert "quotation_id" in _definition(
        url, "generated_documents", "ck_generated_documents_has_subject"
    )
    assert "quotation_id" in _columns(url, "documents")
    sources = _definition(url, "quotation_lines", "ck_quotation_lines_price_source_valid")
    assert "'price_list'" in sources
    codes = asyncio.run(
        _run(url, "SELECT code FROM document_types WHERE code IN ('QUOTATION', 'SUPPLIER_PO')")
    )
    assert {str(r[0]) for r in codes} == OURS

    command.downgrade(empty_db, str(PARENT))
    for table in TABLES:
        assert _types(url, table) == before[table], table
    assert "quotation_id" not in _definition(
        url, "generated_documents", "ck_generated_documents_has_subject"
    )
    assert "quotation_id" not in _columns(url, "documents")
    assert "archived_at" not in _columns(url, "quotations")
    sources = _definition(url, "quotation_lines", "ck_quotation_lines_price_source_valid")
    assert "'price_list'" not in sources
    assert "'last_quotation'" in sources
    assert (
        asyncio.run(
            _run(url, "SELECT code FROM document_types WHERE code IN ('QUOTATION', 'SUPPLIER_PO')")
        )
        == []
    )
    command.upgrade(empty_db, "head")

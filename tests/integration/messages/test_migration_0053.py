"""Migration 0053 composes with other branches: its CHECK values (document type `DRAFT`, approval
automation `manual` and route `sent_by_person`) are added to what the database allows, values
another branch added from the same parent survive, and a downgrade removes exactly its own."""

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
    .get_revision("0053")
    .down_revision
)
CHECKS = {
    ("generated_documents", "document_type_code"): {"DRAFT"},
    ("document_templates", "document_type_code"): {"DRAFT"},
    ("approvals", "automation"): {"manual"},
    ("approvals", "route"): {"sent_by_person"},
    ("approvals", "route_reason"): {"sent_by_person"},
}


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


def _lc_cover(url: str) -> str:
    [(name,)] = asyncio.run(_run(url, "SELECT name FROM document_types WHERE code = 'LC_COVER'"))
    return str(name)


def test_checks_extend_the_live_values_and_the_downgrade_removes_only_ours(
    empty_db: Config,
) -> None:
    dsn = empty_db.attributes["dsn"]
    assert isinstance(dsn, SecretStr)
    url = dsn.get_secret_value()
    command.upgrade(empty_db, PARENT)
    # Another branch added values from the same parent (sales: QUOTATION; a new automation).
    asyncio.run(
        _run(
            url,
            "ALTER TABLE generated_documents DROP CONSTRAINT ck_generated_documents_document_type_code_valid",
        )
    )
    parent_types = _values(url, "document_templates", "document_type_code")
    allowed = ", ".join(f"'{v}'" for v in sorted(parent_types | {"QUOTATION"}))
    asyncio.run(
        _run(
            url,
            "ALTER TABLE generated_documents ADD CONSTRAINT"
            f" ck_generated_documents_document_type_code_valid CHECK (document_type_code IN ({allowed}))",
        )
    )
    before = {key: _values(url, *key) for key in CHECKS}
    assert "QUOTATION" in before[("generated_documents", "document_type_code")]
    assert "LC_COVER" in before[("generated_documents", "document_type_code")]
    old_name = _lc_cover(url)

    command.upgrade(empty_db, "0053")
    for key, ours in CHECKS.items():
        assert _values(url, *key) == before[key] | ours, key
    assert _lc_cover(url) == "Bank covering letter (LC presentation or collection)"
    kinds = _values(url, "file_links", "subject_type")
    assert _values(url, "outbound_messages", "subject_type") == kinds
    assert _values(url, "message_templates", "subject_type") == kinds
    assert {"customs_declaration", "bank_submission", "price_list"} <= kinds

    command.downgrade(empty_db, PARENT)
    for key in CHECKS:
        assert _values(url, *key) == before[key], key
    assert _lc_cover(url) == old_name
    command.upgrade(empty_db, "head")

"""Migration 0071 composes with other branches: its CHECK values (compose type `COA`, record
subjects `product_certificate` and `inspection`, the `inspection_id` subject of generated
documents) are added to what the database allows, values another branch added from the same
parent survive, and the downgrade removes exactly its own."""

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

_REVISION = ScriptDirectory.from_config(Config(str(ROOT / "alembic.ini"))).get_revision("0071")
assert _REVISION is not None
assert isinstance(_REVISION.down_revision, str)
PARENT: str = _REVISION.down_revision
SUBJECT_TABLES = (
    "comments",
    "file_links",
    "interactions",
    "outbound_messages",
    "message_templates",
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


def _values(url: str, table: str, column: str) -> set[str]:
    return set(re.findall(r"'([^']+)'", _definition(url, table, f"ck_{table}_{column}_valid")))


def _codes(url: str, sql: str) -> set[str]:
    return {str(r[0]) for r in asyncio.run(_run(url, sql))}


def test_checks_extend_the_live_values_and_the_downgrade_removes_only_ours(
    empty_db: Config,
) -> None:
    dsn = empty_db.attributes["dsn"]
    assert isinstance(dsn, SecretStr)
    url = dsn.get_secret_value()
    command.upgrade(empty_db, PARENT)
    # Another branch added a compose type and a record subject from the same parent.
    types = sorted(_values(url, "generated_documents", "document_type_code") | {"OTHER_BRANCH"})
    allowed = ", ".join(f"'{v}'" for v in types)
    asyncio.run(
        _run(
            url,
            "ALTER TABLE generated_documents DROP CONSTRAINT"
            " ck_generated_documents_document_type_code_valid",
        )
    )
    asyncio.run(
        _run(
            url,
            "ALTER TABLE generated_documents ADD CONSTRAINT"
            f" ck_generated_documents_document_type_code_valid CHECK (document_type_code IN ({allowed}))",
        )
    )
    kinds = sorted(_values(url, "comments", "subject_type") | {"lot"})
    listed = ", ".join(f"'{v}'" for v in kinds)
    asyncio.run(_run(url, "ALTER TABLE comments DROP CONSTRAINT ck_comments_subject_type_valid"))
    asyncio.run(
        _run(
            url,
            "ALTER TABLE comments ADD CONSTRAINT ck_comments_subject_type_valid"
            f" CHECK (subject_type IN ({listed}))",
        )
    )
    before_types = {
        t: _values(url, t, "document_type_code")
        for t in ("generated_documents", "document_templates")
    }
    before_subjects = {t: _values(url, t, "subject_type") for t in SUBJECT_TABLES}
    before_has_subject = _definition(
        url, "generated_documents", "ck_generated_documents_has_subject"
    )
    fields_before = _codes(url, "SELECT key FROM canonical_fields")
    types_before = _codes(url, "SELECT code FROM document_types")

    command.upgrade(empty_db, "0071")
    for table, values in before_types.items():
        assert _values(url, table, "document_type_code") == values | {"COA"}, table
    assert "OTHER_BRANCH" in _values(url, "generated_documents", "document_type_code")
    for table, values in before_subjects.items():
        assert _values(url, table, "subject_type") == values | {
            "product_certificate",
            "inspection",
        }, table
    assert "lot" in _values(url, "comments", "subject_type")
    assert "inspection_id IS NOT NULL" in _definition(
        url, "generated_documents", "ck_generated_documents_has_subject"
    )
    assert _codes(url, "SELECT key FROM canonical_fields") - fields_before == {
        "coa.parameter",
        "coa.method",
        "coa.unit",
        "coa.specification",
        "coa.result",
    }
    assert {"HALAL", "GMP_CERT", "REACH_CONF", "KOSHER_CERT", "FDA_REG"} <= _codes(
        url, "SELECT code FROM document_types"
    ) - types_before
    assert _codes(url, "SELECT code FROM document_types WHERE we_generate AND code = 'COA'") == {
        "COA"
    }

    command.downgrade(empty_db, PARENT)
    for table, values in before_types.items():
        assert _values(url, table, "document_type_code") == values, table
    for table, values in before_subjects.items():
        assert _values(url, table, "subject_type") == values, table
    assert (
        _definition(url, "generated_documents", "ck_generated_documents_has_subject")
        == before_has_subject
    )
    assert _codes(url, "SELECT key FROM canonical_fields") == fields_before
    assert _codes(url, "SELECT code FROM document_types") == types_before
    command.upgrade(empty_db, "head")

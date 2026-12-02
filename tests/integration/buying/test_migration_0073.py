"""Migration 0073 composes with other branches: its record subjects (`goods_receipt`, `lot`,
`vendor_bill`) are added to what the database allows, a subject another branch added from the same
parent survives, and a downgrade removes exactly its own values and tables."""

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
    .get_revision("0073")
    .down_revision
)
OURS = {"goods_receipt", "lot", "vendor_bill"}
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


def _values(url: str, table: str) -> set[str]:
    [(definition,)] = asyncio.run(
        _run(
            url,
            "SELECT pg_get_constraintdef(oid) FROM pg_constraint"
            " WHERE conname = :n AND conrelid = CAST(:t AS regclass)",
            n=f"ck_{table}_subject_type_valid",
            t=table,
        )
    )
    return set(re.findall(r"'([^']+)'", str(definition)))


def _tables(url: str) -> set[str]:
    rows = asyncio.run(_run(url, "SELECT tablename FROM pg_tables WHERE schemaname = 'public'"))
    return {str(r[0]) for r in rows}


def test_subject_checks_extend_the_live_values_and_the_downgrade_removes_only_ours(
    empty_db: Config,
) -> None:
    dsn = empty_db.attributes["dsn"]
    assert isinstance(dsn, SecretStr)
    url = dsn.get_secret_value()
    command.upgrade(empty_db, PARENT)
    # Another branch added a subject from the same parent (product-quality: inspection).
    parent_values = _values(url, "comments")
    listed = ", ".join(f"'{v}'" for v in sorted(parent_values | {"inspection"}))
    asyncio.run(_run(url, "ALTER TABLE comments DROP CONSTRAINT ck_comments_subject_type_valid"))
    asyncio.run(
        _run(
            url,
            "ALTER TABLE comments ADD CONSTRAINT ck_comments_subject_type_valid"
            f" CHECK (subject_type IN ({listed}))",
        )
    )
    before = {t: _values(url, t) for t in SUBJECT_TABLES}
    assert "inspection" in before["comments"]
    assert not OURS & before["comments"]

    command.upgrade(empty_db, "0073")
    for table in SUBJECT_TABLES:
        assert _values(url, table) == before[table] | OURS, table
    assert {"goods_receipts", "lots", "vendor_bills", "purchasing_settings"} <= _tables(url)

    command.downgrade(empty_db, PARENT)
    for table in SUBJECT_TABLES:
        assert _values(url, table) == before[table], table
    assert not {"goods_receipts", "lots", "stock_movements", "vendor_bills"} & _tables(url)
    command.upgrade(empty_db, "head")

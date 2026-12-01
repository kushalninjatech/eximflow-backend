"""Migration 0062 composes with other branches: `outgoing_payment` is added to the subject CHECKs
other migrations left (comments, file links, interactions, outbound messages and the nullable
message templates), values another branch added survive, and the downgrade removes only its own
(ADR 0122)."""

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
    .get_revision("0062")
    .down_revision
)
OURS = {"outgoing_payment"}
TABLES = ("comments", "file_links", "interactions", "outbound_messages", "message_templates")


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


def _tables(url: str) -> set[str]:
    rows = asyncio.run(_run(url, "SELECT tablename FROM pg_tables WHERE schemaname = 'public'"))
    return {str(r[0]) for r in rows}


def test_subject_checks_extend_the_live_values_and_the_downgrade_removes_only_ours(
    empty_db: Config,
) -> None:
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
    before = {t: _values(url, t) for t in TABLES}
    assert "other_kind" in before["comments"]
    assert not OURS & before["file_links"]

    command.upgrade(empty_db, "0062")
    for table in TABLES:
        assert _values(url, table) == before[table] | OURS, table
    assert "IS NULL" in _definition(url, "message_templates")
    assert {"order_advances", "outgoing_payments"} <= _tables(url)

    command.downgrade(empty_db, PARENT)
    for table in TABLES:
        assert _values(url, table) == before[table], table
    assert not {"order_advances", "outgoing_payments"} & _tables(url)
    command.upgrade(empty_db, "head")

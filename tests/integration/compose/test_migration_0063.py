"""Migration 0063 composes with other branches: `BC` and `SHIPPING_ADVICE` are added to the
document types generated documents and templates allow (what the database allows now, so values
another branch added from the same parent survive); the downgrade removes exactly its own values
and the registry row it added."""

from __future__ import annotations

import asyncio
import re
import uuid
from typing import Any

from alembic import command
from alembic.config import Config
from pydantic import SecretStr
from sqlalchemy import text
from sqlalchemy.ext.asyncio import create_async_engine

from tests.integration.test_migrations import empty_db

__all__ = ["empty_db"]

PARENT = "0057"
TABLES = ("generated_documents", "document_templates")
OURS = {"BC", "SHIPPING_ADVICE"}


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
            n=f"ck_{table}_document_type_code_valid",
            t=table,
        )
    )
    return set(re.findall(r"'([^']+)'", str(definition)))


def _registry(url: str, code: str) -> list[Any]:
    return asyncio.run(
        _run(url, "SELECT name, we_generate FROM document_types WHERE code = :c", c=code)
    )


def test_types_extend_the_live_values_and_the_downgrade_removes_only_ours(
    empty_db: Config,
) -> None:
    dsn = empty_db.attributes["dsn"]
    assert isinstance(dsn, SecretStr)
    url = dsn.get_secret_value()
    command.upgrade(empty_db, PARENT)
    # Another branch added a value from the same parent.
    for table in TABLES:
        allowed = ", ".join(f"'{v}'" for v in sorted(_values(url, table) | {"NON_HAZ"}))
        name = f"ck_{table}_document_type_code_valid"
        asyncio.run(_run(url, f"ALTER TABLE {table} DROP CONSTRAINT {name}"))
        asyncio.run(
            _run(
                url,
                f"ALTER TABLE {table} ADD CONSTRAINT {name}"
                f" CHECK (document_type_code IN ({allowed}))",
            )
        )
    before = {table: _values(url, table) for table in TABLES}
    assert all("NON_HAZ" in v and "DRAFT" in v for v in before.values())
    assert _registry(url, "SHIPPING_ADVICE") == []
    assert _registry(url, "BC") != []

    command.upgrade(empty_db, "0063")
    for table in TABLES:
        assert _values(url, table) == before[table] | OURS, table
    assert _registry(url, "SHIPPING_ADVICE") == [("Shipment advice", True)]

    command.downgrade(empty_db, PARENT)
    for table in TABLES:
        assert _values(url, table) == before[table], table
    assert _registry(url, "SHIPPING_ADVICE") == []
    assert _registry(url, "BC") != []  # 0013's row stays
    command.upgrade(empty_db, "head")

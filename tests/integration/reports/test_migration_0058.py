"""Migration 0058 composes with other branches: its CHECK values (export resource `report`,
format `pdf`, the `report:<key>` view pages) are added to what the database allows, values another
branch added from the same parent survive, and a downgrade removes exactly its own (after deleting
the rows that use them)."""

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

PARENT = "0071"
CHECKS = {
    ("exports", "resource"): {"report"},
    ("exports", "format"): {"pdf"},
    ("saved_views", "page"): {
        f"report:{k}"
        for k in (
            "order-book",
            "shipment-register",
            "pending-documents",
            "receivables-ageing",
            "realisation-pending",
            "incentives-pending",
            "export-register",
        )
    },
}
CHECKS[("view_preferences", "page")] = CHECKS[("saved_views", "page")]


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


def _columns(url: str) -> set[str]:
    rows = asyncio.run(
        _run(url, "SELECT column_name FROM information_schema.columns WHERE table_name = 'exports'")
    )
    return {r[0] for r in rows}


def test_checks_extend_the_live_values_and_the_downgrade_removes_only_ours(
    empty_db: Config,
) -> None:
    dsn = empty_db.attributes["dsn"]
    assert isinstance(dsn, SecretStr)
    url = dsn.get_secret_value()
    command.upgrade(empty_db, PARENT)
    # Another branch added a list resource from the same parent.
    parent_resources = _values(url, "exports", "resource")
    allowed = ", ".join(f"'{v}'" for v in sorted(parent_resources | {"lc_register"}))
    asyncio.run(_run(url, "ALTER TABLE exports DROP CONSTRAINT ck_exports_resource_valid"))
    asyncio.run(
        _run(
            url,
            "ALTER TABLE exports ADD CONSTRAINT ck_exports_resource_valid"
            f" CHECK (resource IN ({allowed}))",
        )
    )
    before = {key: _values(url, *key) for key in CHECKS}
    assert "lc_register" in before[("exports", "resource")]
    assert not {"report", "group_by", "sort"} & _columns(url)

    command.upgrade(empty_db, "0058")
    for key, ours in CHECKS.items():
        assert _values(url, *key) == before[key] | ours, key
    assert {"report", "group_by", "sort"} <= _columns(url)
    assert "order-book" in _values(url, "exports", "report")

    command.downgrade(empty_db, PARENT)
    for key in CHECKS:
        assert _values(url, *key) == before[key], key
    assert not {"report", "group_by", "sort"} & _columns(url)
    command.upgrade(empty_db, "head")

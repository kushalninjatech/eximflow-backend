"""Migration 0123 composes with other branches (ADR 0214): its CHECK values (route reason
`allowance_exhausted`, notification kind `ai_allowance`) are added to what the database allows,
values another branch added from the same parent survive, a downgrade removes exactly its own
(after mapping or deleting the rows only they allow), and the usage tables and partition
function come and go cleanly."""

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

PARENT = "0064"
CHECKS = {
    ("approvals", "route_reason"): {"allowance_exhausted"},
    ("notifications", "kind"): {"ai_allowance"},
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


def run(url: str, sql: str, **params: Any) -> list[Any]:
    return asyncio.run(_run(url, sql, **params))


def _values(url: str, table: str, column: str) -> set[str]:
    [(definition,)] = run(
        url,
        "SELECT pg_get_constraintdef(oid) FROM pg_constraint"
        " WHERE conname = :n AND conrelid = CAST(:t AS regclass)",
        n=f"ck_{table}_{column}_valid",
        t=table,
    )
    return set(re.findall(r"'([^']+)'", str(definition)))


def _widen(url: str, table: str, column: str, extra: str) -> None:
    """What another branch from the same parent does: add its own value to the live list."""
    allowed = ", ".join(f"'{v}'" for v in sorted(_values(url, table, column) | {extra}))
    run(url, f"ALTER TABLE {table} DROP CONSTRAINT ck_{table}_{column}_valid")
    run(
        url,
        f"ALTER TABLE {table} ADD CONSTRAINT ck_{table}_{column}_valid CHECK ({column} IN ({allowed}))",
    )


def _tables(url: str) -> set[str]:
    rows = run(url, "SELECT relname FROM pg_class WHERE relname LIKE 'ai_usage_%'")
    return {r[0] for r in rows}


def test_checks_extend_the_live_values_and_the_downgrade_removes_only_ours(
    empty_db: Config,
) -> None:
    dsn = empty_db.attributes["dsn"]
    assert isinstance(dsn, SecretStr)
    url = dsn.get_secret_value()
    command.upgrade(empty_db, PARENT)
    _widen(url, "approvals", "route_reason", "untrusted_trigger")
    _widen(url, "notifications", "kind", "automation_demoted")
    before = {key: _values(url, *key) for key in CHECKS}
    assert "untrusted_trigger" in before[("approvals", "route_reason")]

    command.upgrade(empty_db, "0123")
    for key, ours in CHECKS.items():
        assert _values(url, *key) == before[key] | ours, key
    assert {
        "ai_usage_events",
        "ai_usage_events_default",
        "ai_usage_events_p202611",
        "ai_usage_events_p202712",
        "ai_usage_monthly",
        "ai_usage_allowances",
    } <= _tables(url)
    [(created,)] = run(url, "SELECT ensure_ai_usage_partitions(DATE '2028-03-01', 2)")
    assert created == 2

    command.downgrade(empty_db, PARENT)
    for key in CHECKS:
        assert _values(url, *key) == before[key], key
    assert _tables(url) == set()
    assert run(url, "SELECT to_regprocedure('ensure_ai_usage_partitions(date, integer)')") == [
        (None,)
    ]
    command.upgrade(empty_db, "head")
    assert "ai_usage_events" in _tables(url)

"""Migration 0120 composes with other branches (ADR 0211): `apply_record_change` is added to the
action-type CHECKs that are live when it runs (values another branch added from the same parent
survive), the downgrade removes exactly its own value and tables, and the turn-partition
function creates months like the other partition functions."""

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
    .get_revision("0120")
    .down_revision
)
CHECKS = {
    ("approvals", "action_type"): {"apply_record_change"},
    ("autonomy_policies", "action_type"): {"apply_record_change"},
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


def _exists(url: str, name: str) -> bool:
    [(found,)] = asyncio.run(_run(url, "SELECT to_regclass(:n) IS NOT NULL", n=name))
    return bool(found)


def test_checks_extend_the_live_values_and_the_downgrade_removes_only_ours(
    empty_db: Config,
) -> None:
    dsn = empty_db.attributes["dsn"]
    assert isinstance(dsn, SecretStr)
    url = dsn.get_secret_value()
    command.upgrade(empty_db, PARENT)
    # Another branch added an action type from the same parent.
    for table in ("approvals", "autonomy_policies"):
        live = _values(url, table, "action_type") | {"submit_booking_request"}
        allowed = ", ".join(f"'{v}'" for v in sorted(live))
        asyncio.run(_run(url, f"ALTER TABLE {table} DROP CONSTRAINT ck_{table}_action_type_valid"))
        asyncio.run(
            _run(
                url,
                f"ALTER TABLE {table} ADD CONSTRAINT ck_{table}_action_type_valid"
                f" CHECK (action_type IN ({allowed}))",
            )
        )
    before = {key: _values(url, *key) for key in CHECKS}
    assert not _exists(url, "desk_cases")

    command.upgrade(empty_db, "0120")
    for key, ours in CHECKS.items():
        assert _values(url, *key) == before[key] | ours, key
    for table in ("desk_cases", "desk_case_links", "desk_turns", "desk_turns_default"):
        assert _exists(url, table), table
    month = asyncio.run(_run(url, "SELECT to_char(now(), 'YYYYMM')"))[0][0]
    assert _exists(url, f"desk_turns_p{month}")
    [(created,)] = asyncio.run(
        _run(url, "SELECT ensure_desk_turn_partitions(DATE '2040-01-01', 3)")
    )
    assert created == 3
    [(again,)] = asyncio.run(_run(url, "SELECT ensure_desk_turn_partitions(DATE '2040-01-01', 3)"))
    assert again == 0
    kinds = _values(url, "desk_cases", "subject_type")
    assert kinds == _values(url, "file_links", "subject_type")

    command.downgrade(empty_db, PARENT)
    for key in CHECKS:
        assert _values(url, *key) == before[key], key
    for table in ("desk_cases", "desk_case_links", "desk_turns"):
        assert not _exists(url, table), table
    columns = asyncio.run(
        _run(
            url,
            "SELECT column_name FROM information_schema.columns"
            " WHERE table_name = 'approvals' AND column_name LIKE 'desk_%'",
        )
    )
    assert columns == []
    command.upgrade(empty_db, "head")

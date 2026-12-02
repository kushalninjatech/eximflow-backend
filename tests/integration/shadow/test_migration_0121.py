"""Migration 0121 composes with other branches (ADR 0212): `extraction_runs.trigger` gains
`shadow` on top of whatever the database allows (values another branch added from the same parent
survive), and the downgrade removes exactly its own value, column and tables."""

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

PARENT = "0073"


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


def _columns(url: str, table: str) -> set[str]:
    rows = asyncio.run(
        _run(
            url,
            "SELECT column_name FROM information_schema.columns WHERE table_name = :t",
            t=table,
        )
    )
    return {r[0] for r in rows}


def test_trigger_check_extends_the_live_values_and_the_downgrade_removes_only_ours(
    empty_db: Config,
) -> None:
    dsn = empty_db.attributes["dsn"]
    assert isinstance(dsn, SecretStr)
    url = dsn.get_secret_value()
    command.upgrade(empty_db, PARENT)
    # Another branch added a trigger from the same parent.
    parent = _values(url, "extraction_runs", "trigger")
    allowed = ", ".join(f"'{v}'" for v in sorted(parent | {"bulk"}))
    asyncio.run(
        _run(url, "ALTER TABLE extraction_runs DROP CONSTRAINT ck_extraction_runs_trigger_valid")
    )
    asyncio.run(
        _run(
            url,
            "ALTER TABLE extraction_runs ADD CONSTRAINT ck_extraction_runs_trigger_valid"
            f" CHECK (trigger IN ({allowed}))",
        )
    )
    before = _values(url, "extraction_runs", "trigger")
    assert "bulk" in before

    command.upgrade(empty_db, "0121")
    assert _values(url, "extraction_runs", "trigger") == before | {"shadow"}
    assert "mode" in _columns(url, "ai_feature_settings")
    for table in ("shadow_runs", "shadow_runs_default", "shadow_matches", "ai_job_metrics_daily"):
        assert _exists(url, table), table
    assert _exists(url, f"shadow_runs_p{2026}12")

    command.downgrade(empty_db, PARENT)
    assert _values(url, "extraction_runs", "trigger") == before
    assert "mode" not in _columns(url, "ai_feature_settings")
    for table in ("shadow_runs", "shadow_matches", "ai_job_metrics_daily"):
        assert not _exists(url, table), table
    command.upgrade(empty_db, "head")

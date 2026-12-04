"""Migration 0325 (BM-203): `shadow_matches` gains the reviewer's note columns; rows already there
survive both ways and stay unreviewed."""

from __future__ import annotations

import asyncio
import uuid
from typing import Any

from alembic import command
from alembic.config import Config
from pydantic import SecretStr
from sqlalchemy import text
from sqlalchemy.ext.asyncio import create_async_engine

from tests.integration.test_migrations import empty_db

__all__ = ["empty_db"]

PARENT = "0310"
NEW = {"reviewed_at", "reviewed_by", "review_note"}


async def _run(dsn: str, tenant: uuid.UUID, sql: str, **params: Any) -> list[Any]:
    engine = create_async_engine(dsn)
    try:
        async with engine.begin() as conn:
            await conn.execute(text(f"SET LOCAL app.tenant_id = '{tenant}'"))
            result = await conn.execute(text(sql), params)
            return list(result.all()) if result.returns_rows else []
    finally:
        await engine.dispose()


def _columns(url: str) -> set[str]:
    rows = asyncio.run(
        _run(
            url,
            uuid.uuid4(),
            "SELECT column_name FROM information_schema.columns"
            " WHERE table_name = 'shadow_matches'",
        )
    )
    return {r[0] for r in rows}


def test_ac6_migration_round_trip(empty_db: Config) -> None:
    dsn = empty_db.attributes["dsn"]
    assert isinstance(dsn, SecretStr)
    url = dsn.get_secret_value()
    tenant, match_id = uuid.uuid4(), uuid.uuid4()
    command.upgrade(empty_db, PARENT)
    assert not NEW & _columns(url)
    asyncio.run(
        _run(
            url,
            tenant,
            "INSERT INTO shadow_matches (id, tenant_id, shadow_run_id, run_created_at, job,"
            " verdict, critical_error, field_scores, fields_scored, fields_matched, details)"
            " VALUES (:id, :t, :r, now(), 'follow_ups', 'miss', false, '{}', 0, 0, '{}')",
            id=match_id,
            t=tenant,
            r=uuid.uuid4(),
        )
    )

    command.upgrade(empty_db, "0325")
    assert _columns(url) >= NEW
    [row] = asyncio.run(
        _run(
            url,
            tenant,
            "SELECT verdict, reviewed_at, reviewed_by, review_note FROM shadow_matches"
            " WHERE id = :id",
            id=match_id,
        )
    )
    assert tuple(row) == ("miss", None, None, None)
    asyncio.run(
        _run(
            url,
            tenant,
            "UPDATE shadow_matches SET reviewed_at = now(), reviewed_by = :u,"
            " review_note = 'The person was right' WHERE id = :id",
            id=match_id,
            u=uuid.uuid4(),
        )
    )

    command.downgrade(empty_db, PARENT)
    assert not NEW & _columns(url)
    [(verdict,)] = asyncio.run(
        _run(url, tenant, "SELECT verdict FROM shadow_matches WHERE id = :id", id=match_id)
    )
    assert verdict == "miss"
    command.upgrade(empty_db, "head")
    assert _columns(url) >= NEW

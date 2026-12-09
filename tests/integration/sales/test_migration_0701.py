"""Migration 0701 (enquiry owner, #653): adds `requirements.owner_user_id` with its FK and index and
widens the `notifications.kind` CHECK by exactly `enquiry_assigned`; the downgrade removes them
(deleting those notifications first) and existing rows stay unassigned."""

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

PARENT = str(
    ScriptDirectory.from_config(Config(str(ROOT / "alembic.ini")))
    .get_revision("0701")
    .down_revision
)
KIND = "enquiry_assigned"


async def _run(dsn: str, sql: str, **params: Any) -> list[Any]:
    engine = create_async_engine(dsn)
    try:
        async with engine.begin() as conn:
            await conn.execute(text(f"SET LOCAL app.tenant_id = '{uuid.uuid4()}'"))
            result = await conn.execute(text(sql), params)
            return list(result.all()) if result.returns_rows else []
    finally:
        await engine.dispose()


def _query(url: str, sql: str, **params: Any) -> list[Any]:
    return asyncio.run(_run(url, sql, **params))


def _allowed(url: str) -> set[str]:
    [(definition,)] = _query(
        url,
        "SELECT pg_get_constraintdef(oid) FROM pg_constraint"
        " WHERE conname = 'ck_notifications_kind_valid'",
    )
    return set(re.findall(r"'([^']+)'", str(definition)))


def _has_column(url: str) -> bool:
    return bool(
        _query(
            url,
            "SELECT 1 FROM information_schema.columns"
            " WHERE table_name = 'requirements' AND column_name = 'owner_user_id'",
        )
    )


def test_round_trip(empty_db: Config) -> None:
    dsn = empty_db.attributes["dsn"]
    assert isinstance(dsn, SecretStr)
    url = dsn.get_secret_value()

    command.upgrade(empty_db, PARENT)
    before = _allowed(url)
    assert KIND not in before
    assert not _has_column(url)

    command.upgrade(empty_db, "0701")
    assert _has_column(url)
    [(data_type, nullable)] = _query(
        url,
        "SELECT data_type, is_nullable FROM information_schema.columns"
        " WHERE table_name = 'requirements' AND column_name = 'owner_user_id'",
    )
    assert (data_type, nullable) == ("uuid", "YES")
    [(definition,)] = _query(
        url,
        "SELECT pg_get_constraintdef(oid) FROM pg_constraint"
        " WHERE conname = 'fk_requirements_owner_user_id_users'",
    )
    assert "REFERENCES users(id)" in definition
    assert "ON DELETE SET NULL" in definition
    [(index,)] = _query(
        url, "SELECT indexdef FROM pg_indexes WHERE indexname = 'ix_requirements_owner'"
    )
    assert "(tenant_id, owner_user_id)" in index
    assert _allowed(url) == before | {KIND}

    command.downgrade(empty_db, PARENT)
    assert not _has_column(url)
    assert _allowed(url) == before
    assert not _query(url, "SELECT 1 FROM pg_indexes WHERE indexname = 'ix_requirements_owner'")
    command.upgrade(empty_db, "head")
    assert _has_column(url)

"""Migration 0041 keeps the data: `deleted_at` values move to `archived_at` and back, and existing
tasks get their record (the shipment, else what they were about)."""

from __future__ import annotations

import asyncio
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

# Migration 0041's parent: the data below is written in the schema just before it.
PARENT = (
    ScriptDirectory.from_config(Config(str(ROOT / "alembic.ini")))
    .get_revision("0041")
    .down_revision
)

TENANT = uuid.uuid4()
PARTY = uuid.uuid4()
TASK = uuid.uuid4()


async def _run(dsn: str, sql: str, **params: Any) -> list[Any]:
    engine = create_async_engine(dsn)
    try:
        async with engine.begin() as conn:
            await conn.execute(text(f"SET LOCAL app.tenant_id = '{TENANT}'"))
            result = await conn.execute(text(sql), params)
            return list(result.all()) if result.returns_rows else []
    finally:
        await engine.dispose()


def test_upgrade_moves_archive_marks_and_backfills_task_records(empty_db: Config) -> None:
    dsn = empty_db.attributes["dsn"]
    assert isinstance(dsn, SecretStr)
    url = dsn.get_secret_value()
    command.upgrade(empty_db, PARENT)
    asyncio.run(
        _run(
            url,
            "INSERT INTO parties (id, tenant_id, legal_name, roles, country, tax_ids,"
            " email_domains, is_active, version, deleted_at) VALUES (:id, :t, 'Old Synthetic',"
            " ARRAY['customer'], 'DE', '[]'::jsonb, ARRAY[]::varchar[], true, 1, now())",
            id=PARTY,
            t=TENANT,
        )
    )
    asyncio.run(
        _run(
            url,
            "INSERT INTO tasks (id, tenant_id, subject_type, subject_id, title, assignee_type,"
            " status, source) VALUES (:id, :t, 'party', :p, 'Call back', 'human', 'open', 'manual')",
            id=TASK,
            t=TENANT,
            p=PARTY,
        )
    )
    command.upgrade(empty_db, "0041")
    [(archived,)] = asyncio.run(_run(url, "SELECT archived_at IS NOT NULL FROM parties"))
    assert archived is True
    [task] = asyncio.run(
        _run(
            url,
            "SELECT record_type, record_id, priority, version FROM tasks WHERE id = :id",
            id=TASK,
        )
    )
    assert tuple(task) == ("party", PARTY, "normal", 1)
    command.downgrade(empty_db, PARENT)
    [(deleted,)] = asyncio.run(_run(url, "SELECT deleted_at IS NOT NULL FROM parties"))
    assert deleted is True
    command.upgrade(empty_db, "head")

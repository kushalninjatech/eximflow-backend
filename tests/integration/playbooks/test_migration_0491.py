"""Migration 0491 (ADR 0390): `playbooks` comes and goes with its RLS and live-name index, `playbook`
is added to what `tasks.source` allows on top of whatever other branches added, and the downgrade
removes only that value and refuses while a task still has it."""

from __future__ import annotations

import asyncio
import re
import uuid
from typing import Any

import pytest
from alembic import command
from alembic.config import Config
from pydantic import SecretStr
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError
from sqlalchemy.ext.asyncio import create_async_engine

from tests.integration.test_migrations import empty_db

__all__ = ["empty_db"]

PARENT = "0469"
TENANT = uuid.uuid4()


async def _run(dsn: str, sql: str, **params: Any) -> list[Any]:
    engine = create_async_engine(dsn)
    try:
        async with engine.begin() as conn:
            await conn.execute(text(f"SET LOCAL app.tenant_id = '{TENANT}'"))
            result = await conn.execute(text(sql), params)
            return list(result.all()) if result.returns_rows else []
    finally:
        await engine.dispose()


def run(url: str, sql: str, **params: Any) -> list[Any]:
    return asyncio.run(_run(url, sql, **params))


def _source_values(url: str) -> set[str]:
    [(definition,)] = run(
        url,
        "SELECT pg_get_constraintdef(oid) FROM pg_constraint"
        " WHERE conname = 'ck_tasks_source_valid' AND conrelid = CAST('tasks' AS regclass)",
    )
    return set(re.findall(r"'([^']+)'", str(definition)))


def _widen(url: str, extra: str) -> None:
    """What another branch from the same parent does: add its own value to the live list."""
    allowed = ", ".join(f"'{v}'" for v in sorted(_source_values(url) | {extra}))
    run(url, "ALTER TABLE tasks DROP CONSTRAINT ck_tasks_source_valid")
    run(
        url, f"ALTER TABLE tasks ADD CONSTRAINT ck_tasks_source_valid CHECK (source IN ({allowed}))"
    )


def _add_task(url: str, source: str) -> None:
    record = uuid.uuid4()
    run(
        url,
        "INSERT INTO tasks (id, tenant_id, record_type, record_id, title, assignee_type, status,"
        " source, version) VALUES (:id, :tenant, 'task', :record, 'Submit VGM', 'human', 'open',"
        " :source, 1)",
        id=uuid.uuid4(),
        tenant=TENANT,
        record=record,
        source=source,
    )


def _forced(url: str) -> bool:
    [(forced,)] = run(url, "SELECT relforcerowsecurity FROM pg_class WHERE relname = 'tasks'")
    return bool(forced)


def _playbooks(url: str) -> bool:
    return run(url, "SELECT to_regclass('playbooks')") != [(None,)]


def test_ac8_check_keeps_existing_values(empty_db: Config) -> None:
    dsn = empty_db.attributes["dsn"]
    assert isinstance(dsn, SecretStr)
    url = dsn.get_secret_value()
    command.upgrade(empty_db, PARENT)
    _widen(url, "other_branch_source")
    before = _source_values(url)
    assert {"manual", "timer", "ai", "tracking", "other_branch_source"} <= before
    assert "playbook" not in before
    assert not _playbooks(url)

    command.upgrade(empty_db, "0491")
    after = _source_values(url)
    assert after == before | {"playbook"}
    assert _playbooks(url)
    _add_task(url, "playbook")  # the new value is accepted
    with pytest.raises(DBAPIError):
        _add_task(url, "not_a_source")

    # RLS is forced on the new table and the live name is unique per tenant, any case.
    [(rls, forced)] = run(
        url,
        "SELECT relrowsecurity, relforcerowsecurity FROM pg_class WHERE relname = 'playbooks'",
    )
    assert (rls, forced) == (True, True)
    insert = (
        "INSERT INTO playbooks (id, tenant_id, name, steps, version)"
        " VALUES (:id, :tenant, :name, '[]', 1)"
    )
    run(url, insert, id=uuid.uuid4(), tenant=TENANT, name="Export")
    with pytest.raises(DBAPIError):
        run(url, insert, id=uuid.uuid4(), tenant=TENANT, name="EXPORT")
    with pytest.raises(DBAPIError):
        run(url, insert, id=uuid.uuid4(), tenant=TENANT, name="  ")

    # With no playbook task left, the downgrade removes only our value.
    run(url, "DELETE FROM tasks WHERE source = 'playbook'")
    command.downgrade(empty_db, PARENT)
    assert _source_values(url) == before
    assert not _playbooks(url)
    assert _forced(url)
    command.upgrade(empty_db, "head")
    assert _playbooks(url)
    assert "playbook" in _source_values(url)


def test_ac8_downgrade_refuses_with_playbook_tasks(empty_db: Config) -> None:
    dsn = empty_db.attributes["dsn"]
    assert isinstance(dsn, SecretStr)
    url = dsn.get_secret_value()
    command.upgrade(empty_db, "0491")
    _add_task(url, "playbook")
    _add_task(url, "manual")

    with pytest.raises(RuntimeError, match="tasks created from a playbook"):
        command.downgrade(empty_db, PARENT)
    # Nothing changed: the table, the allowed value, the task and the forced policy are all there.
    assert _playbooks(url)
    assert "playbook" in _source_values(url)
    assert _forced(url)
    [(count,)] = run(url, "SELECT count(*) FROM tasks WHERE source = 'playbook'")
    assert count == 1

    run(url, "DELETE FROM tasks WHERE source = 'playbook'")
    command.downgrade(empty_db, PARENT)
    assert not _playbooks(url)
    assert "playbook" not in _source_values(url)
    [(left,)] = run(url, "SELECT count(*) FROM tasks")
    assert left == 1
    assert _forced(url)
    command.upgrade(empty_db, "head")

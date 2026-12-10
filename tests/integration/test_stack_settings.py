"""The integration stack itself (#798): tests-only non-durable Postgres, one migration per container
into the `eximflow_tmpl` template, and databases that are isolated copies of it."""

from __future__ import annotations

import uuid
from pathlib import Path
from typing import Any

from alembic.config import Config
from alembic.script import ScriptDirectory
from pydantic import SecretStr
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

from app.core.config import Settings
from tests.integration.conftest import (
    TEMPLATE_DB,
    PrivateStack,
    StackTiming,
    provision_workspace,
)

ROOT = Path(__file__).resolve().parents[2]


def _database(settings: Settings) -> str:
    return settings.postgres_migrate_dsn.get_secret_value().rsplit("/", 1)[1]


async def _as_superuser(dsn: SecretStr, database: str, sql: str, **params: Any) -> list[Any]:
    host = dsn.get_secret_value().split("@", 1)[1].rsplit("/", 1)[0]
    engine = create_async_engine(f"postgresql+asyncpg://postgres:postgres@{host}/{database}")
    try:
        async with engine.connect() as conn:
            return list((await conn.execute(text(sql), params)).all())
    finally:
        await engine.dispose()


def _script_head() -> str:
    head = ScriptDirectory.from_config(Config(str(ROOT / "alembic.ini"))).get_current_head()
    assert head is not None
    return head


async def test_postgres_runs_non_durable(stack_settings: Settings) -> None:
    dsn = stack_settings.postgres_migrate_dsn
    db = _database(stack_settings)
    for setting in ("fsync", "synchronous_commit", "full_page_writes"):
        assert await _as_superuser(dsn, db, f"SHOW {setting}") == [("off",)], setting
    [(data_dir,)] = await _as_superuser(dsn, db, "SHOW data_directory")
    [(mounts,)] = await _as_superuser(dsn, db, "SELECT pg_read_file('/proc/mounts')")
    on_tmpfs = [line for line in mounts.splitlines() if line.split()[1:3] == [data_dir, "tmpfs"]]
    assert on_tmpfs, f"{data_dir} is not a tmpfs mount:\n{mounts}"


async def test_private_stack_is_a_template_clone(
    stack_settings: Settings, private_stack: PrivateStack
) -> None:
    dsn = stack_settings.postgres_migrate_dsn
    templates = await _as_superuser(
        dsn,
        "postgres",
        "SELECT datname FROM pg_database WHERE datistemplate AND datname = :name",
        name=TEMPLATE_DB,
    )
    assert templates == [(TEMPLATE_DB,)]
    head = _script_head()
    for settings in (private_stack.settings, stack_settings):
        db = _database(settings)
        assert db != TEMPLATE_DB
        assert await _as_superuser(dsn, db, "SELECT version_num FROM alembic_version") == [
            (head,)
        ], db
    assert await _as_superuser(dsn, TEMPLATE_DB, "SELECT version_num FROM alembic_version") == [
        (head,)
    ]


async def test_migrations_run_once_per_container(
    stack_timing: StackTiming, private_stack: PrivateStack
) -> None:
    # This worker's container was migrated once (into the template) and the module's private
    # database, already set up, did not migrate again.
    assert stack_timing.migrations == 1
    assert "migrate" in stack_timing.line()
    assert "clone" in stack_timing.line()


async def test_template_clones_are_isolated(
    stack_settings: Settings,
    api_sessions: async_sessionmaker[AsyncSession],
    private_stack: PrivateStack,
) -> None:
    dsn = stack_settings.postgres_migrate_dsn
    worker_db, private_db = _database(stack_settings), _database(private_stack.settings)
    mine = await provision_workspace(api_sessions)
    theirs = await provision_workspace(private_stack.api_sessions)
    found = "SELECT id FROM tenants WHERE id = :id"
    assert await _as_superuser(dsn, worker_db, found, id=mine.tenant_id) == [(mine.tenant_id,)]
    assert await _as_superuser(dsn, private_db, found, id=mine.tenant_id) == []
    assert await _as_superuser(dsn, private_db, found, id=theirs.tenant_id) == [(theirs.tenant_id,)]
    assert await _as_superuser(dsn, worker_db, found, id=theirs.tenant_id) == []
    for tenant in (mine.tenant_id, theirs.tenant_id, uuid.uuid4()):
        assert await _as_superuser(dsn, TEMPLATE_DB, found, id=tenant) == []

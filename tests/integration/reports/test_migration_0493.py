"""Migration 0493 (dashboards): upgrades and downgrades cleanly, keeps the table under forced
row-level security, and its partial unique index allows one live default dashboard per tenant."""

from __future__ import annotations

import asyncio
import uuid
from datetime import UTC, datetime
from typing import Any

import pytest
from alembic import command
from alembic.config import Config
from pydantic import SecretStr
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import create_async_engine

from tests.integration.test_migrations import empty_db

__all__ = ["empty_db"]

PARENT = "0301"
INSERT = (
    "INSERT INTO dashboards (id, tenant_id, name, scope, is_default, archived_at, version)"
    " VALUES (:id, :tid, :name, :scope, :is_default, :archived_at, 1)"
)


async def _run(dsn: str, tenant: uuid.UUID | None, sql: str, **params: Any) -> list[Any]:
    engine = create_async_engine(dsn)
    try:
        async with engine.begin() as conn:
            await conn.execute(text(f"SET LOCAL app.tenant_id = '{tenant or uuid.uuid4()}'"))
            result = await conn.execute(text(sql), params)
            return list(result.all()) if result.returns_rows else []
    finally:
        await engine.dispose()


def _insert(
    url: str,
    tenant: uuid.UUID,
    *,
    name: str = "Board",
    scope: str = "team",
    is_default: bool = False,
    archived: bool = False,
) -> None:
    asyncio.run(
        _run(
            url,
            tenant,
            INSERT,
            id=uuid.uuid4(),
            tid=tenant,
            name=name,
            scope=scope,
            is_default=is_default,
            archived_at=datetime(2026, 12, 1, tzinfo=UTC) if archived else None,
        )
    )


def _query(url: str, sql: str, **params: Any) -> list[Any]:
    return asyncio.run(_run(url, None, sql, **params))


def test_ac8_migration(empty_db: Config) -> None:
    dsn = empty_db.attributes["dsn"]
    assert isinstance(dsn, SecretStr)
    url = dsn.get_secret_value()
    exists = "SELECT to_regclass('public.dashboards') IS NOT NULL"

    command.upgrade(empty_db, PARENT)
    assert _query(url, exists) == [(False,)]

    command.upgrade(empty_db, "0493")
    assert _query(url, exists) == [(True,)]
    columns = {
        r[0]: (r[1], r[2])
        for r in _query(
            url,
            "SELECT column_name, data_type, is_nullable FROM information_schema.columns"
            " WHERE table_name = 'dashboards'",
        )
    }
    assert columns["widgets"] == ("jsonb", "NO")
    assert columns["owner_user_id"] == ("uuid", "YES")
    assert columns["is_default"] == ("boolean", "NO")
    assert {"name", "description", "scope", "version", "archived_at", "created_by"} <= set(columns)

    # Forced row-level security with the tenant policy, and the app role's grants.
    [(enabled, forced)] = _query(
        url,
        "SELECT relrowsecurity, relforcerowsecurity FROM pg_class WHERE relname = 'dashboards'",
    )
    assert (enabled, forced) == (True, True)
    assert _query(url, "SELECT policyname FROM pg_policies WHERE tablename = 'dashboards'") == [
        ("tenant_isolation",)
    ]
    assert _query(
        url,
        "SELECT has_table_privilege('eximflow_app', 'dashboards', 'SELECT, INSERT, UPDATE, DELETE')",
    ) == [(True,)]

    indexes = {
        r[0] for r in _query(url, "SELECT indexname FROM pg_indexes WHERE tablename = 'dashboards'")
    }
    assert {
        "ux_dashboards_default",
        "ix_dashboards_scope_owner",
        "ix_dashboards_tenant_id",
    } <= indexes

    # One live default per tenant: a second is refused; another tenant, and archived ones, are fine.
    a, b = uuid.uuid4(), uuid.uuid4()
    _insert(url, a, name="Default", is_default=True)
    with pytest.raises(IntegrityError):
        _insert(url, a, name="Second default", is_default=True)
    _insert(url, b, name="Default", is_default=True)
    _insert(url, a, name="Archived default", is_default=True, archived=True)
    _insert(url, a, name="Not default")
    # A row of another tenant is invisible, and cannot be written for another tenant.
    assert _query(url, "SELECT count(*) FROM dashboards") == [(0,)]
    with pytest.raises(Exception, match="row-level security"):
        asyncio.run(
            _run(
                url,
                a,
                INSERT,
                id=uuid.uuid4(),
                tid=b,
                name="x",
                scope="team",
                is_default=False,
                archived_at=None,
            )
        )

    # The CHECKs: scope, a name, and an owner exactly for user dashboards.
    with pytest.raises(IntegrityError):
        _insert(url, a, scope="everyone")
    with pytest.raises(IntegrityError):
        _insert(url, a, name="   ")
    with pytest.raises(IntegrityError):
        _insert(url, a, scope="user")  # a personal dashboard needs an owner

    command.downgrade(empty_db, PARENT)
    assert _query(url, exists) == [(False,)]
    command.upgrade(empty_db, "head")
    assert _query(url, exists) == [(True,)]

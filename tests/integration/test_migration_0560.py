"""Migration 0560 (#98, ADR 0432): the `push_subscriptions` table with forced RLS, one row per
endpoint and workspace; the downgrade drops it and the upgrade runs again."""

from __future__ import annotations

import asyncio
from typing import Any

from alembic import command
from alembic.config import Config
from pydantic import SecretStr
from sqlalchemy import text
from sqlalchemy.ext.asyncio import create_async_engine

from tests.integration.test_migrations import ROOT, empty_db  # noqa: F401

PARENT = "0585"
TABLE = "push_subscriptions"


async def _query(dsn: str, sql: str, **params: Any) -> list[tuple[Any, ...]]:
    engine = create_async_engine(dsn)
    try:
        async with engine.connect() as conn:
            return [tuple(r) for r in (await conn.execute(text(sql), params)).all()]
    finally:
        await engine.dispose()


def _dsn(cfg: Config) -> str:
    dsn = cfg.attributes["dsn"]
    assert isinstance(dsn, SecretStr)
    return dsn.get_secret_value()


def _columns(dsn: str) -> dict[str, tuple[Any, ...]]:
    found = asyncio.run(
        _query(
            dsn,
            "SELECT column_name, is_nullable, data_type FROM information_schema.columns "
            "WHERE table_name = :t",
            t=TABLE,
        )
    )
    return {name: (nullable, kind) for name, nullable, kind in found}


def test_the_table_has_rls_and_a_unique_endpoint_per_workspace_and_round_trips(
    empty_db: Config,  # noqa: F811
) -> None:
    dsn = _dsn(empty_db)
    command.upgrade(empty_db, PARENT)
    assert _columns(dsn) == {}

    command.upgrade(empty_db, "0560")
    columns = _columns(dsn)
    assert set(columns) == {
        "id",
        "tenant_id",
        "user_id",
        "endpoint",
        "p256dh",
        "auth",
        "user_agent",
        "last_success_at",
        "failure_count",
        "disabled_at",
        "created_at",
        "updated_at",
    }
    assert columns["endpoint"][0] == "NO"
    assert columns["user_agent"][0] == "YES"
    assert columns["failure_count"][0] == "NO"

    rls = asyncio.run(
        _query(
            dsn,
            "SELECT relrowsecurity, relforcerowsecurity FROM pg_class WHERE relname = :t",
            t=TABLE,
        )
    )
    assert rls == [(True, True)]
    policies = asyncio.run(
        _query(dsn, "SELECT policyname FROM pg_policies WHERE tablename = :t", t=TABLE)
    )
    assert policies, "the tenant policy exists"
    unique = asyncio.run(
        _query(
            dsn,
            "SELECT indexdef FROM pg_indexes WHERE tablename = :t "
            "AND indexname = 'uq_push_subscriptions_endpoint'",
            t=TABLE,
        )
    )
    assert len(unique) == 1
    assert "UNIQUE" in unique[0][0]
    assert "(tenant_id, endpoint)" in unique[0][0]

    command.downgrade(empty_db, PARENT)
    assert _columns(dsn) == {}
    command.upgrade(empty_db, "head")
    assert set(_columns(dsn)) == set(columns)

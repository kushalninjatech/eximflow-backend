"""Migration 0075 composes with other branches (the live-constraint rule): `integration_failed`
joins the notification kinds the database allows, a kind another branch added from the same
parent survives, and the downgrade removes exactly its own value (and its rows) plus its tables
and functions."""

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
    .get_revision("0075")
    .down_revision
)
NEW_TABLES = {
    "custom_roles",
    "api_keys",
    "api_key_requests",
    "webhook_subscriptions",
    "webhook_deliveries",
    "webhook_delivery_attempts",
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


def _kinds(url: str) -> set[str]:
    [(definition,)] = asyncio.run(
        _run(
            url,
            "SELECT pg_get_constraintdef(oid) FROM pg_constraint"
            " WHERE conname = 'ck_notifications_kind_valid'"
            " AND conrelid = CAST('notifications' AS regclass)",
        )
    )
    return set(re.findall(r"'([^']+)'", str(definition)))


def _tables(url: str) -> set[str]:
    rows = asyncio.run(_run(url, "SELECT tablename FROM pg_tables WHERE schemaname = 'public'"))
    return {str(r[0]) for r in rows}


def _functions(url: str) -> set[str]:
    rows = asyncio.run(
        _run(
            url,
            "SELECT proname FROM pg_proc WHERE proname LIKE '%api_key%' OR proname LIKE "
            "'purge_webhook_deliveries'",
        )
    )
    return {str(r[0]) for r in rows}


def test_kinds_extend_the_live_values_and_the_downgrade_removes_only_ours(
    empty_db: Config,
) -> None:
    dsn = empty_db.attributes["dsn"]
    assert isinstance(dsn, SecretStr)
    url = dsn.get_secret_value()
    command.upgrade(empty_db, PARENT)
    parent = _kinds(url)
    # Another branch added a kind from the same parent.
    allowed = ", ".join(f"'{v}'" for v in sorted(parent | {"report_ready"}))
    asyncio.run(_run(url, "ALTER TABLE notifications DROP CONSTRAINT ck_notifications_kind_valid"))
    asyncio.run(
        _run(
            url,
            "ALTER TABLE notifications ADD CONSTRAINT ck_notifications_kind_valid"
            f" CHECK (kind IN ({allowed}))",
        )
    )
    before = _kinds(url)
    assert not NEW_TABLES & _tables(url)

    command.upgrade(empty_db, "0075")
    assert _kinds(url) == before | {"integration_failed"}
    assert _tables(url) >= NEW_TABLES
    assert _functions(url) == {
        "tenant_for_api_key",
        "purge_api_key_requests",
        "purge_webhook_deliveries",
    }

    command.downgrade(empty_db, PARENT)
    assert _kinds(url) == before
    assert not NEW_TABLES & _tables(url)
    assert _functions(url) == set()
    command.upgrade(empty_db, "head")

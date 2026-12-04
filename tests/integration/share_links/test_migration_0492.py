"""Migration 0492 (share links): upgrades and downgrades cleanly, keeps `share_links` under forced
row-level security, and `tenant_for_share_link` is a SECURITY DEFINER function owned by the
scheduler role with the same grants as `tenant_for_api_key` (migration 0075)."""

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

from app.db.rls import APP_ROLE, SCHEDULER_ROLE
from tests.integration.test_migrations import ROOT, empty_db

__all__ = ["empty_db"]

PARENT = str(
    ScriptDirectory.from_config(Config(str(ROOT / "alembic.ini")))
    .get_revision("0492")
    .down_revision
)
EXISTS = "SELECT to_regclass('public.share_links') IS NOT NULL"
FUNCTION = (
    "SELECT p.prosecdef, pg_get_userbyid(p.proowner), p.proconfig,"
    " has_function_privilege(:app, p.oid, 'EXECUTE'),"
    " has_function_privilege('public', p.oid, 'EXECUTE')"
    " FROM pg_proc p WHERE p.proname = :name"
)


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


def _function(url: str, name: str) -> list[Any]:
    return _query(url, FUNCTION, app=APP_ROLE, name=name)


def test_migration_0492_upgrades_and_downgrades(empty_db: Config) -> None:
    dsn = empty_db.attributes["dsn"]
    assert isinstance(dsn, SecretStr)
    url = dsn.get_secret_value()

    command.upgrade(empty_db, PARENT)
    assert _query(url, EXISTS) == [(False,)]
    assert _function(url, "tenant_for_share_link") == []

    command.upgrade(empty_db, "0492")
    assert _query(url, EXISTS) == [(True,)]
    columns = {
        r[0]: (r[1], r[2])
        for r in _query(
            url,
            "SELECT column_name, data_type, is_nullable FROM information_schema.columns"
            " WHERE table_name = 'share_links'",
        )
    }
    assert columns["key_id"] == ("character varying", "NO")
    assert columns["secret_hash"] == ("character", "NO")
    assert columns["document_ids"] == ("ARRAY", "NO")
    assert columns["expires_at"] == ("timestamp with time zone", "NO")
    assert columns["approved"] == ("boolean", "NO")
    assert columns["view_count"] == ("integer", "NO")
    assert columns["recipient_email"] == ("character varying", "YES")
    assert {"revoked_at", "revoked_by", "last_viewed_at", "approval_id", "tenant_id"} <= set(
        columns
    )

    [(enabled, forced)] = _query(
        url,
        "SELECT relrowsecurity, relforcerowsecurity FROM pg_class WHERE relname = 'share_links'",
    )
    assert (enabled, forced) == (True, True)
    assert _query(url, "SELECT policyname FROM pg_policies WHERE tablename = 'share_links'") == [
        ("tenant_isolation",)
    ]
    indexes = {
        r[0]
        for r in _query(url, "SELECT indexname FROM pg_indexes WHERE tablename = 'share_links'")
    }
    assert {"ix_share_links_tenant_shipment", "uq_share_links_key_id"} <= indexes

    # The lookup is owned and granted exactly like tenant_for_api_key.
    [ours] = _function(url, "tenant_for_share_link")
    [theirs] = _function(url, "tenant_for_api_key")
    definer, owner, config, app_may, public_may = ours
    assert definer is True
    assert owner == SCHEDULER_ROLE
    assert config == ["search_path=public, pg_temp"]
    assert app_may is True
    assert public_may is False
    assert ours == theirs
    # The scheduler role may read the table (the function runs as it) but create nothing.
    assert _query(
        url,
        "SELECT has_table_privilege(:role, 'share_links', 'SELECT'),"
        " has_schema_privilege(:role, 'public', 'CREATE')",
        role=SCHEDULER_ROLE,
    ) == [(True, False)]
    # Unknown key id: NULL.
    assert _query(url, "SELECT tenant_for_share_link('abcdefghijklmnop')") == [(None,)]

    command.downgrade(empty_db, PARENT)
    assert _query(url, EXISTS) == [(False,)]
    assert _function(url, "tenant_for_share_link") == []
    command.upgrade(empty_db, "head")
    assert _query(url, EXISTS) == [(True,)]

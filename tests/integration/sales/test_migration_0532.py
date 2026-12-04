"""Migration 0532 (lead sources, #316): upgrades and downgrades cleanly, keeps `lead_sources` under
forced row-level security, `tenant_for_lead_source` is a SECURITY DEFINER lookup granted like
`tenant_for_share_link`, and the CHECKs it extends gain exactly its values and lose them again."""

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

from app.db.rls import APP_ROLE, SCHEDULER_ROLE
from tests.integration.test_migrations import ROOT, empty_db

__all__ = ["empty_db"]

PARENT = str(
    ScriptDirectory.from_config(Config(str(ROOT / "alembic.ini")))
    .get_revision("0532")
    .down_revision
)
EXISTS = "SELECT to_regclass('public.lead_sources') IS NOT NULL"
FUNCTION = (
    "SELECT p.prosecdef, pg_get_userbyid(p.proowner), p.proconfig,"
    " has_function_privilege(:app, p.oid, 'EXECUTE'),"
    " has_function_privilege('public', p.oid, 'EXECUTE')"
    " FROM pg_proc p WHERE p.proname = :name"
)
CHECKS = {
    ("requirements", "source_channel"): {"website", "marketplace"},
    ("imports", "kind"): {"leads"},
    ("notifications", "kind"): {"lead_received"},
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


def _query(url: str, sql: str, **params: Any) -> list[Any]:
    return asyncio.run(_run(url, sql, **params))


def _allowed(url: str, table: str, column: str) -> set[str]:
    [(definition,)] = _query(
        url,
        "SELECT pg_get_constraintdef(oid) FROM pg_constraint"
        " WHERE conname = :name AND conrelid = CAST(:table AS regclass)",
        name=f"ck_{table}_{column}_valid",
        table=table,
    )
    return set(re.findall(r"'([^']+)'", str(definition)))


def _columns(url: str, table: str) -> dict[str, tuple[str, str]]:
    return {
        r[0]: (r[1], r[2])
        for r in _query(
            url,
            "SELECT column_name, data_type, is_nullable FROM information_schema.columns"
            " WHERE table_name = :table",
            table=table,
        )
    }


def test_migration_0532_round_trip(empty_db: Config) -> None:
    dsn = empty_db.attributes["dsn"]
    assert isinstance(dsn, SecretStr)
    url = dsn.get_secret_value()

    command.upgrade(empty_db, PARENT)
    assert _query(url, EXISTS) == [(False,)]
    before = {key: _allowed(url, *key) for key in CHECKS}
    for key, added in CHECKS.items():
        assert not (before[key] & added), key
    assert "lead" not in _columns(url, "requirements")

    command.upgrade(empty_db, "0532")
    assert _query(url, EXISTS) == [(True,)]
    columns = _columns(url, "lead_sources")
    assert columns["token"] == ("character varying", "NO")
    assert columns["secret_encrypted"] == ("bytea", "YES")
    assert columns["field_map"] == ("jsonb", "NO")
    assert columns["enabled"] == ("boolean", "NO")
    assert columns["default_owner_id"] == ("uuid", "YES")
    assert {"auth_mode", "kind", "marketplace", "last_lead_at", "version", "archived_at"} <= set(
        columns
    )
    requirements = _columns(url, "requirements")
    assert requirements["lead_source_id"] == ("uuid", "YES")
    assert requirements["lead"] == ("jsonb", "YES")
    assert requirements["lead_duplicates"] == ("integer", "NO")
    for key, added in CHECKS.items():
        assert _allowed(url, *key) == before[key] | added, key

    [(enabled, forced)] = _query(
        url,
        "SELECT relrowsecurity, relforcerowsecurity FROM pg_class WHERE relname = 'lead_sources'",
    )
    assert (enabled, forced) == (True, True)
    assert _query(url, "SELECT policyname FROM pg_policies WHERE tablename = 'lead_sources'") == [
        ("tenant_isolation",)
    ]
    indexes = {
        r[0]
        for r in _query(url, "SELECT indexname FROM pg_indexes WHERE tablename = 'lead_sources'")
    }
    assert {"uq_lead_sources_token", "uq_lead_sources_tenant_name"} <= indexes

    # The lookup is owned and granted exactly like tenant_for_share_link.
    [ours] = _query(url, FUNCTION, app=APP_ROLE, name="tenant_for_lead_source")
    [theirs] = _query(url, FUNCTION, app=APP_ROLE, name="tenant_for_share_link")
    definer, owner, config, app_may, public_may = ours
    assert definer is True
    assert owner == SCHEDULER_ROLE
    assert config == ["search_path=public, pg_temp"]
    assert (app_may, public_may) == (True, False)
    assert ours == theirs
    assert _query(url, "SELECT tenant_for_lead_source('lsk_unknown')") == [(None,)]

    command.downgrade(empty_db, PARENT)
    assert _query(url, EXISTS) == [(False,)]
    assert _query(url, FUNCTION, app=APP_ROLE, name="tenant_for_lead_source") == []
    assert "lead" not in _columns(url, "requirements")
    for key in CHECKS:
        assert _allowed(url, *key) == before[key], key
    command.upgrade(empty_db, "head")
    assert _query(url, EXISTS) == [(True,)]

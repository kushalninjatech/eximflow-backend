"""Migration 0311 (#61): `invitation_tenant(uuid)` is a SECURITY DEFINER function owned by the
scheduler role, granted like `tenant_for_share_link` (0492) / `tenant_for_api_key` (0075), that
returns a tenant id only; the downgrade removes it and the upgrade runs again."""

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
    .get_revision("0311")
    .down_revision
)
FUNCTION = (
    "SELECT p.prosecdef, pg_get_userbyid(p.proowner), p.proconfig,"
    " has_function_privilege(:app, p.oid, 'EXECUTE'),"
    " has_function_privilege('public', p.oid, 'EXECUTE')"
    " FROM pg_proc p WHERE p.proname = :name"
)
RESULT_TYPE = (
    "SELECT pg_get_function_result(p.oid), pg_get_function_identity_arguments(p.oid)"
    " FROM pg_proc p WHERE p.proname = 'invitation_tenant'"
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


def test_ac6_security_definer_returns_a_tenant_id_and_round_trips(empty_db: Config) -> None:
    dsn = empty_db.attributes["dsn"]
    assert isinstance(dsn, SecretStr)
    url = dsn.get_secret_value()

    command.upgrade(empty_db, PARENT)
    assert _function(url, "invitation_tenant") == []
    assert _query(
        url, "SELECT has_table_privilege(:role, 'invitations', 'SELECT')", role=SCHEDULER_ROLE
    ) == [(False,)]

    command.upgrade(empty_db, "0311")
    [ours] = _function(url, "invitation_tenant")
    [theirs] = _function(url, "tenant_for_api_key")
    definer, owner, config, app_may, public_may = ours
    assert definer is True
    assert owner == SCHEDULER_ROLE
    assert config == ["search_path=public, pg_temp"]
    assert app_may is True
    assert public_may is False
    assert ours == theirs
    # One uuid in, one uuid out: a tenant id and nothing else.
    assert _query(url, RESULT_TYPE) == [("uuid", "p_invitation_id uuid")]
    # The scheduler role may read the table (the function runs as it) but create nothing.
    assert _query(
        url,
        "SELECT has_table_privilege(:role, 'invitations', 'SELECT'),"
        " has_table_privilege(:role, 'invitations', 'UPDATE'),"
        " has_schema_privilege(:role, 'public', 'CREATE')",
        role=SCHEDULER_ROLE,
    ) == [(True, False, False)]
    # Unknown id: NULL.
    assert _query(url, "SELECT invitation_tenant(:id)", id=uuid.uuid4()) == [(None,)]

    command.downgrade(empty_db, PARENT)
    assert _function(url, "invitation_tenant") == []
    assert _query(
        url, "SELECT has_table_privilege(:role, 'invitations', 'SELECT')", role=SCHEDULER_ROLE
    ) == [(False,)]
    command.upgrade(empty_db, "head")
    assert len(_function(url, "invitation_tenant")) == 1

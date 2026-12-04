"""Migration 0496 (ADR 0395): the three accounting tables arrive with forced RLS and the tenant
policy, one workspace never sees or changes another's rows, the one-ledger index is partial, and
the downgrade removes the tables cleanly. Runs on its own fresh database."""

from __future__ import annotations

import asyncio
import uuid
from typing import Any

import pytest
from alembic import command
from alembic.config import Config
from alembic.script import ScriptDirectory
from pydantic import SecretStr
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError
from sqlalchemy.ext.asyncio import create_async_engine

from tests.integration.test_migrations import ROOT, empty_db

__all__ = ["empty_db"]

SCRIPT = ScriptDirectory.from_config(Config(str(ROOT / "alembic.ini")))
PARENT = SCRIPT.get_revision("0496").down_revision
TABLES = {"accounting_connections", "accounting_mappings", "accounting_sync_items"}


async def _run(dsn: str, tenant: uuid.UUID, *statements: str) -> list[Any]:
    """Statements in one transaction as `tenant` (RLS applies: the tables force it)."""
    engine = create_async_engine(dsn)
    try:
        async with engine.begin() as conn:
            await conn.execute(text(f"SET LOCAL app.tenant_id = '{tenant}'"))
            result: list[Any] = []
            for statement in statements:
                res = await conn.execute(text(statement))
                result = list(res.all()) if res.returns_rows else [res.rowcount]
            return result
    finally:
        await engine.dispose()


def _rls(url: str) -> dict[str, tuple[bool, bool, bool]]:
    rows = asyncio.run(
        _run(
            url,
            uuid.uuid4(),
            "SELECT c.relname, c.relrowsecurity, c.relforcerowsecurity,"
            " EXISTS (SELECT 1 FROM pg_policies p WHERE p.tablename = c.relname"
            " AND p.policyname = 'tenant_isolation')"
            " FROM pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace"
            " WHERE n.nspname = 'public' AND c.relkind = 'r'",
        )
    )
    return {str(r[0]): (bool(r[1]), bool(r[2]), bool(r[3])) for r in rows}


def _seed(tenant: uuid.UUID) -> list[str]:
    return [
        "INSERT INTO accounting_connections (id, tenant_id, provider, status, credentials_ref,"
        f" connected_at, version) VALUES (gen_random_uuid(), '{tenant}', 'xero', 'connected',"
        " 'enc:v1:synthetic', now(), 1)",
        "INSERT INTO accounting_mappings (id, tenant_id, provider, kind, local_key, external_id)"
        f" VALUES (gen_random_uuid(), '{tenant}', 'xero', 'account', 'export_sales', 'acc-200')",
        "INSERT INTO accounting_sync_items (id, tenant_id, provider, record_type, record_id,"
        " action, record_version, idempotency_key, status, attempts, next_attempt_at) VALUES"
        f" (gen_random_uuid(), '{tenant}', 'xero', 'invoice', gen_random_uuid(), 'create', 3,"
        f" 'xero:invoice:{uuid.uuid4()}:create:3', 'pending', 0, now())",
    ]


def test_ac7_isolation_and_migration(empty_db: Config) -> None:
    dsn = empty_db.attributes["dsn"]
    assert isinstance(dsn, SecretStr)
    url = dsn.get_secret_value()
    assert PARENT is not None
    command.upgrade(empty_db, PARENT)
    assert not TABLES & set(_rls(url))

    command.upgrade(empty_db, "0496")
    rls = _rls(url)
    for table in TABLES:
        assert rls[table] == (True, True, True), table

    a, b = uuid.uuid4(), uuid.uuid4()
    asyncio.run(_run(url, a, *_seed(a)))
    for table in TABLES:
        # Tenant A sees its row; tenant B sees, changes and deletes nothing of A's.
        assert asyncio.run(_run(url, a, f"SELECT count(*) FROM {table}")) == [(1,)]
        assert asyncio.run(_run(url, b, f"SELECT count(*) FROM {table}")) == [(0,)]
        assert asyncio.run(_run(url, b, f"UPDATE {table} SET updated_at = now()")) == [0]
        assert asyncio.run(_run(url, b, f"DELETE FROM {table}")) == [0]
        assert asyncio.run(_run(url, a, f"SELECT count(*) FROM {table}")) == [(1,)]
    # B can't write rows into A's workspace either (the policy's WITH CHECK).
    with pytest.raises(DBAPIError, match="row-level security"):
        asyncio.run(_run(url, b, _seed(a)[1].replace("export_sales", "domestic_sales")))

    # A create cancelled before it was sent stays as the log; unknown statuses are refused.
    cancelled = _seed(a)[2].replace("'pending'", "'cancelled'")
    assert asyncio.run(_run(url, a, cancelled)) == [1]
    with pytest.raises(DBAPIError, match="ck_accounting_sync_items_status_valid"):
        asyncio.run(_run(url, a, _seed(a)[2].replace("'pending'", "'dropped'")))

    # One ledger per workspace: a second active connection is refused, a disconnected one isn't.
    with pytest.raises(DBAPIError, match="uq_accounting_connections_active"):
        asyncio.run(
            _run(
                url,
                a,
                "INSERT INTO accounting_connections (id, tenant_id, provider, status,"
                f" connected_at, version) VALUES (gen_random_uuid(), '{a}', 'quickbooks',"
                " 'connected', now(), 1)",
            )
        )
    asyncio.run(
        _run(
            url,
            a,
            "INSERT INTO accounting_connections (id, tenant_id, provider, status, connected_at,"
            f" disconnected_at, version) VALUES (gen_random_uuid(), '{a}', 'quickbooks',"
            " 'disconnected', now(), now(), 1)",
        )
    )
    [(definition,)] = asyncio.run(
        _run(
            url,
            a,
            "SELECT indexdef FROM pg_indexes WHERE indexname = 'uq_accounting_connections_active'",
        )
    )
    assert "WHERE" in str(definition)
    assert "disconnected" in str(definition)

    command.downgrade(empty_db, PARENT)
    assert not TABLES & set(_rls(url))
    command.upgrade(empty_db, "head")
    assert set(_rls(url)) >= TABLES

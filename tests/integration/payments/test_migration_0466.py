"""Migration 0466 (ADR 0376): the three duty-relief ledger tables arrive with forced RLS and the
tenant policy, the partial unique indexes exist, and the downgrade removes exactly them."""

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

SCRIPT = ScriptDirectory.from_config(Config(str(ROOT / "alembic.ini")))
PARENT = SCRIPT.get_revision("0466").down_revision
NEW_TABLES = {"relief_authorisations", "relief_authorisation_items", "relief_authorisation_links"}
PARTIAL_INDEXES = {
    "uq_relief_authorisations_number": "archived_at IS NULL",
    "uq_relief_authorisation_links_claim": "claim_id IS NOT NULL",
}


async def _run(dsn: str, sql: str) -> list[Any]:
    engine = create_async_engine(dsn)
    try:
        async with engine.begin() as conn:
            await conn.execute(text(f"SET LOCAL app.tenant_id = '{uuid.uuid4()}'"))
            result = await conn.execute(text(sql))
            return list(result.all()) if result.returns_rows else []
    finally:
        await engine.dispose()


def _rls(url: str) -> dict[str, tuple[bool, bool, bool]]:
    rows = asyncio.run(
        _run(
            url,
            "SELECT c.relname, c.relrowsecurity, c.relforcerowsecurity,"
            " EXISTS (SELECT 1 FROM pg_policies p WHERE p.tablename = c.relname"
            " AND p.policyname = 'tenant_isolation')"
            " FROM pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace"
            " WHERE n.nspname = 'public' AND c.relkind = 'r'",
        )
    )
    return {str(r[0]): (bool(r[1]), bool(r[2]), bool(r[3])) for r in rows}


def _indexes(url: str) -> dict[str, str]:
    rows = asyncio.run(
        _run(
            url,
            "SELECT indexname, indexdef FROM pg_indexes WHERE schemaname = 'public'"
            " AND tablename LIKE 'relief_authorisation%'",
        )
    )
    return {str(r[0]): str(r[1]) for r in rows}


def test_migration_0466_upgrades_and_downgrades_cleanly(empty_db: Config) -> None:
    dsn = empty_db.attributes["dsn"]
    assert isinstance(dsn, SecretStr)
    url = dsn.get_secret_value()
    assert PARENT is not None
    command.upgrade(empty_db, PARENT)
    assert not NEW_TABLES & set(_rls(url))

    command.upgrade(empty_db, "0466")
    rls = _rls(url)
    for table in NEW_TABLES:
        assert rls[table] == (True, True, True), table
    indexes = _indexes(url)
    for name, where in PARTIAL_INDEXES.items():
        assert "UNIQUE" in indexes[name], name
        assert where in indexes[name], name

    command.downgrade(empty_db, PARENT)
    assert not NEW_TABLES & set(_rls(url))
    assert _indexes(url) == {}

    command.upgrade(empty_db, "head")
    assert set(_rls(url)) >= NEW_TABLES

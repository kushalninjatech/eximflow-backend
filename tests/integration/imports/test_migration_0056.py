"""Migration 0056 (ADR 0106): import rows of the one-step importer move to the wizard's shape
(`error` -> `invalid`, string errors -> objects, summaries renamed, a version and no edits), and
the downgrade maps them back (contacts imports, which the old schema can't hold, are dropped).

Runs on its own fresh database: upgrade to 0056's parent, seed as the superuser (RLS is FORCEd),
upgrade, check, downgrade, check.
"""

from __future__ import annotations

import asyncio
import json
import uuid
from collections.abc import Iterator
from typing import Any

import pytest
from alembic import command
from alembic.config import Config
from pydantic import SecretStr
from sqlalchemy import text
from sqlalchemy.ext.asyncio import create_async_engine

from app.core.config import Settings
from tests.integration.test_migrations import ROOT, _admin, _with_db

TENANT = uuid.uuid4()
IMPORT = uuid.uuid4()
PARENT = "0040"


@pytest.fixture(scope="module")
def db(stack_settings: Settings) -> Iterator[tuple[Config, str]]:
    name = f"mig0056_{uuid.uuid4().hex[:8]}"
    superuser = _with_db(
        stack_settings.postgres_migrate_dsn,
        user="postgres",
        password="postgres",
        database="postgres",
    )
    asyncio.run(_admin(superuser, f"CREATE DATABASE {name} OWNER eximflow_owner"))
    target = _with_db(
        stack_settings.postgres_migrate_dsn, user="postgres", password="postgres", database=name
    )
    asyncio.run(
        _admin(
            target,
            "ALTER SCHEMA public OWNER TO eximflow_owner",
            "GRANT USAGE ON SCHEMA public TO eximflow_app",
            "REVOKE CREATE ON SCHEMA public FROM PUBLIC",
        )
    )
    cfg = Config(str(ROOT / "alembic.ini"))
    cfg.attributes["dsn"] = SecretStr(
        _with_db(
            stack_settings.postgres_migrate_dsn,
            user="eximflow_owner",
            password="eximflow_owner",
            database=name,
        )
    )
    yield cfg, target
    asyncio.run(_admin(superuser, f"DROP DATABASE IF EXISTS {name} WITH (FORCE)"))


async def _run(dsn: str, sql: str, params: dict[str, Any]) -> list[Any]:
    engine = create_async_engine(dsn)
    try:
        async with engine.begin() as conn:
            result = await conn.execute(text(sql), params)
            return list(result.all()) if result.returns_rows else []
    finally:
        await engine.dispose()


def run(dsn: str, sql: str, **params: Any) -> list[Any]:
    return asyncio.run(_run(dsn, sql, params))


def _seed(dsn: str) -> None:
    run(
        dsn,
        "INSERT INTO tenants (id, name, slug, status, home_cell, country, base_currency,"
        " timezone, locale, fiscal_year_start_month, trade_roles) VALUES (:id, 'Synthetic',"
        " :slug, 'active', 'local', 'IN', 'INR', 'UTC', 'en', 4, '{}')",
        id=TENANT,
        slug=f"synthetic-{TENANT.hex[:8]}",
    )
    run(
        dsn,
        "INSERT INTO imports (id, tenant_id, kind, status, filename, file_key, file_sha256,"
        " size_bytes, row_count, headers, proposal, mapping, summary) VALUES (:id, :t,"
        " 'products', 'completed', 'old.csv', 'k', :sha, 10, 2, '[]', '[]', '{\"0\": \"sku\"}',"
        " CAST(:summary AS jsonb))",
        id=IMPORT,
        t=TENANT,
        sha="0" * 64,
        summary=json.dumps({"created": 1, "duplicate": 0, "error": 1, "skipped": 0}),
    )
    for number, status, errors in (
        (2, "created", []),
        (3, "error", ["Unknown unit 'bushels'.", "SKU is empty."]),
    ):
        run(
            dsn,
            "INSERT INTO import_rows (id, tenant_id, import_id, row_number, cells, status, errors)"
            " VALUES (:id, :t, :i, :n, '[\"x\"]', :s, CAST(:e AS jsonb))",
            id=uuid.uuid4(),
            t=TENANT,
            i=IMPORT,
            n=number,
            s=status,
            e=json.dumps(errors),
        )


def _rows(dsn: str) -> dict[int, tuple[Any, ...]]:
    out = run(
        dsn,
        "SELECT row_number, status, errors FROM import_rows WHERE import_id = :i",
        i=IMPORT,
    )
    return {r[0]: (r[1], r[2]) for r in out}


def _summary(dsn: str) -> dict[str, int]:
    return run(dsn, "SELECT summary FROM imports WHERE id = :i", i=IMPORT)[0][0]  # type: ignore[no-any-return]


def test_0056_upgrades_and_downgrades_import_rows(db: tuple[Config, str]) -> None:
    cfg, dsn = db
    command.upgrade(cfg, PARENT)
    _seed(dsn)

    command.upgrade(cfg, "0056")
    rows = _rows(dsn)
    assert rows[2] == ("created", [])
    assert rows[3] == (
        "invalid",
        [
            {"field": None, "code": "invalid", "message": "Unknown unit 'bushels'."},
            {"field": None, "code": "invalid", "message": "SKU is empty."},
        ],
    )
    assert run(dsn, "SELECT DISTINCT version, edits, parent_id FROM import_rows") == [(1, {}, None)]
    assert _summary(dsn) == {"created": 1, "duplicate": 0, "invalid": 1, "skipped": 0}
    forced = run(
        dsn,
        "SELECT relname, relforcerowsecurity FROM pg_class"
        " WHERE relname IN ('imports', 'import_rows') ORDER BY relname",
    )
    assert forced == [("import_rows", True), ("imports", True)]
    # The new values are accepted.
    run(
        dsn,
        "INSERT INTO imports (id, tenant_id, kind, status, filename, file_key, file_sha256,"
        " size_bytes, row_count, headers, proposal, summary) VALUES (:id, :t, 'contacts',"
        " 'validated', 'c.csv', 'k2', :sha, 1, 1, '[]', '[]', '{}')",
        id=uuid.uuid4(),
        t=TENANT,
        sha="1" * 64,
    )
    run(
        dsn,
        "UPDATE import_rows SET status = 'valid' WHERE row_number = 2 AND import_id = :i",
        i=IMPORT,
    )

    command.downgrade(cfg, PARENT)
    rows = _rows(dsn)
    assert rows[2] == ("pending", [])
    assert rows[3] == ("error", ["Unknown unit 'bushels'.", "SKU is empty."])
    assert _summary(dsn) == {"created": 1, "duplicate": 0, "error": 1, "skipped": 0}
    assert run(dsn, "SELECT count(*) FROM imports WHERE kind = 'contacts'") == [(0,)]
    columns = run(
        dsn,
        "SELECT column_name FROM information_schema.columns WHERE table_name = 'import_rows'"
        " AND column_name IN ('version', 'edits', 'parent_id')",
    )
    assert columns == []
    command.upgrade(cfg, "head")

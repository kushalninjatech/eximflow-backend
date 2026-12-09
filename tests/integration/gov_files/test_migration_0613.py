"""Migration 0613 (ADR 0396): `gov_file_runs` with forced RLS and the `GOV_FILE` document type.

The round trip runs with a tenant's run linked to a `GOV_FILE` document: the downgrade drops the
runs, retypes the document to `OTHER` and removes the type; the upgrade brings both back.
"""

from __future__ import annotations

import asyncio
import uuid
from typing import Any

from alembic import command
from alembic.config import Config
from alembic.script import ScriptDirectory
from pydantic import SecretStr
from sqlalchemy import make_url, text
from sqlalchemy.ext.asyncio import create_async_engine

from tests.integration.test_migrations import ROOT, empty_db

__all__ = ["empty_db"]

CODE = "GOV_FILE"
# 0613's parent wherever the chain puts it (the orchestrator may re-chain it at merge).
PARENT = (
    ScriptDirectory.from_config(Config(str(ROOT / "alembic.ini")))
    .get_revision("0613")
    .down_revision
)
TENANT = "00000000000000000000000000000613"
DOCUMENT = "000000000000000000000000000006d3"
RUN = "000000000000000000000000000006a3"
SEED_TENANT = (
    "INSERT INTO tenants (id, name, slug, status, home_cell, country, base_currency, timezone,"
    " locale, fiscal_year_start_month, trade_roles, signatories) VALUES"
    " (:t, 'syn', 'syn-0613', 'active', 'in-1', 'IN', 'INR', 'UTC', 'en', 4,"
    " ARRAY['exporter'], '[]'::jsonb)"
)
SEED_DOCUMENT = (
    "INSERT INTO documents (id, tenant_id, lineage_id, version, is_current, document_type_code,"
    " source, status, storage_key, sha256, mime_type, size_bytes, original_filename,"
    " render_status) VALUES (:d, :t, :d, 1, true, :c, 'generated', 'draft', 'syn/0613.json',"
    " repeat('b', 64), 'application/json', 2, 'syn-einvoice.json', 'failed')"
)
SEED_RUN = (
    "INSERT INTO gov_file_runs (id, tenant_id, kind_code, pack_code, direction, record_type,"
    " record_ids, document_id, row_count, applied_count, problem_count) VALUES"
    " (:r, :t, 'SYN_EXPORT_JSON', 'IN', 'export_file', 'invoice', ARRAY[:t]::uuid[], :d, 1, 0, 0)"
)


async def _run(dsn: str, sql: str, **params: Any) -> list[Any]:
    engine = create_async_engine(dsn)
    try:
        async with engine.begin() as conn:
            result = await conn.execute(text(sql), params)
            return list(result.all()) if result.returns_rows else []
    finally:
        await engine.dispose()


def run(dsn: str, sql: str, **params: Any) -> list[Any]:
    return asyncio.run(_run(dsn, sql, **params))


def _codes(url: str) -> list[Any]:
    return run(
        url, "SELECT code, we_generate, category FROM document_types WHERE code = :c", c=CODE
    )


def _table(url: str) -> list[Any]:
    return run(
        url,
        "SELECT relrowsecurity, relforcerowsecurity FROM pg_class WHERE relname = 'gov_file_runs'",
    )


def test_ac8_round_trip(empty_db: Config) -> None:
    dsn = empty_db.attributes["dsn"]
    assert isinstance(dsn, SecretStr)
    url = dsn.get_secret_value()
    assert isinstance(PARENT, str)
    command.upgrade(empty_db, PARENT)
    assert _codes(url) == []
    assert _table(url) == []

    command.upgrade(empty_db, "0613")
    assert _codes(url) == [(CODE, False, "regulatory")]
    assert _table(url) == [(True, True)]

    # A tenant's run linked to its drafted file, written past RLS as the cluster superuser.
    superuser = make_url(url).set(username="postgres", password="postgres")
    admin = superuser.render_as_string(hide_password=False)
    run(admin, SEED_TENANT, t=TENANT)
    run(admin, SEED_DOCUMENT, d=DOCUMENT, t=TENANT, c=CODE)
    run(admin, SEED_RUN, r=RUN, t=TENANT, d=DOCUMENT)
    # The app role sees no run without a tenant set (forced RLS).
    assert run(url, "SELECT count(*) FROM gov_file_runs") == [(0,)]
    assert run(admin, "SELECT document_id FROM gov_file_runs WHERE id = :r", r=RUN) == [
        (uuid.UUID(DOCUMENT),)
    ]

    command.downgrade(empty_db, PARENT)
    assert _codes(url) == []
    assert _table(url) == []
    retyped = run(admin, "SELECT document_type_code FROM documents WHERE id = :d", d=DOCUMENT)
    assert retyped == [("OTHER",)]
    forced = run(url, "SELECT relforcerowsecurity FROM pg_class WHERE relname = 'documents'")
    assert forced == [(True,)]

    command.upgrade(empty_db, "0613")
    assert _codes(url) == [(CODE, False, "regulatory")]
    assert _table(url) == [(True, True)]
    # Deleting a drafted file clears the run's pointer (ON DELETE SET NULL), not the run.
    run(admin, "UPDATE documents SET document_type_code = :c WHERE id = :d", c=CODE, d=DOCUMENT)
    run(admin, SEED_RUN, r=RUN, t=TENANT, d=DOCUMENT)
    run(admin, "DELETE FROM documents WHERE id = :d", d=DOCUMENT)
    assert run(admin, "SELECT document_id FROM gov_file_runs WHERE id = :r", r=RUN) == [(None,)]
    command.upgrade(empty_db, "head")

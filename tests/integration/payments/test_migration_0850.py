"""Migration 0850 (#258, ADR 0374): `bank_statements` and `bank_statement_lines` with forced RLS,
the checks that keep a line honest, and the `BANK_STATEMENT` document type.

The round trip runs with a tenant's statement linked to a `BANK_STATEMENT` document: the downgrade
drops both tables, retypes the document to `OTHER` and removes the type; the upgrade brings them
back. It runs on its own database (`empty_db`), never the shared one.
"""

from __future__ import annotations

import asyncio
from typing import Any

import pytest
from alembic import command
from alembic.config import Config
from alembic.script import ScriptDirectory
from pydantic import SecretStr
from sqlalchemy import make_url, text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import create_async_engine

from tests.integration.test_migrations import ROOT, empty_db

__all__ = ["empty_db"]

CODE = "BANK_STATEMENT"
REVISION = "0850"
# 0850's parent wherever the chain puts it (the orchestrator re-chains it at merge).
PARENT = (
    ScriptDirectory.from_config(Config(str(ROOT / "alembic.ini")))
    .get_revision(REVISION)
    .down_revision
)
TENANT = "00000000000000000000000000000850"
DOCUMENT = "000000000000000000000000000008d0"
STATEMENT = "000000000000000000000000000008a0"
LINE = "000000000000000000000000000008b0"
SEED_TENANT = (
    "INSERT INTO tenants (id, name, slug, status, home_cell, country, base_currency, timezone,"
    " locale, fiscal_year_start_month, trade_roles, signatories) VALUES"
    " (:t, 'syn', 'syn-0850', 'active', 'in-1', 'IN', 'INR', 'UTC', 'en', 4,"
    " ARRAY['exporter'], '[]'::jsonb)"
)
SEED_DOCUMENT = (
    "INSERT INTO documents (id, tenant_id, lineage_id, version, is_current, document_type_code,"
    " source, status, storage_key, sha256, mime_type, size_bytes, original_filename,"
    " render_status) VALUES (:d, :t, :d, 1, true, :c, 'generated', 'draft', 'syn/0850.sta',"
    " repeat('b', 64), 'text/plain', 2, 'syn-statement.sta', 'failed')"
)
SEED_STATEMENT = (
    "INSERT INTO bank_statements (id, tenant_id, ref, format, currency, document_id, file_sha256,"
    " line_count, credit_count, debit_count) VALUES"
    " (:s, :t, 'BST/26-27/0001', 'mt940', 'USD', :d, repeat('a', 64), 1, 0, 1)"
)
SEED_LINE = (
    "INSERT INTO bank_statement_lines (id, tenant_id, statement_id, line_no, direction, amount,"
    " currency, value_date, dedupe_key{extra_columns}) VALUES"
    " (:l, :t, :s, 1, 'debit', 12040, 'USD', '2026-12-02', :k{extra_values})"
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


def _type(url: str) -> list[Any]:
    return run(
        url, "SELECT code, we_generate, category FROM document_types WHERE code = :c", c=CODE
    )


def _tables(url: str) -> list[Any]:
    return run(
        url,
        "SELECT relname, relrowsecurity, relforcerowsecurity FROM pg_class"
        " WHERE relname IN ('bank_statements', 'bank_statement_lines') ORDER BY relname",
    )


def _line(extra: dict[str, str] | None = None, line_id: str = LINE) -> tuple[str, dict[str, str]]:
    extra = extra or {}
    sql = SEED_LINE.format(
        extra_columns="".join(f", {k}" for k in extra),
        extra_values="".join(f", {v}" for v in extra.values()),
    )
    return sql, {"l": line_id, "k": f"key-{line_id}"}


def test_round_trip_rls_checks_and_the_document_type(empty_db: Config) -> None:
    dsn = empty_db.attributes["dsn"]
    assert isinstance(dsn, SecretStr)
    url = dsn.get_secret_value()
    assert isinstance(PARENT, str)
    command.upgrade(empty_db, PARENT)
    assert _type(url) == []
    assert _tables(url) == []

    command.upgrade(empty_db, REVISION)
    assert _type(url) == [(CODE, False, "financial")]
    assert _tables(url) == [
        ("bank_statement_lines", True, True),
        ("bank_statements", True, True),
    ]

    superuser = make_url(url).set(username="postgres", password="postgres")
    admin = superuser.render_as_string(hide_password=False)
    run(admin, SEED_TENANT, t=TENANT)
    run(admin, SEED_DOCUMENT, d=DOCUMENT, t=TENANT, c=CODE)
    run(admin, SEED_STATEMENT, s=STATEMENT, t=TENANT, d=DOCUMENT)
    sql, params = _line()
    run(admin, sql, t=TENANT, s=STATEMENT, **params)
    # The app role sees no row without a tenant set (forced RLS).
    assert run(url, "SELECT count(*) FROM bank_statements") == [(0,)]
    assert run(url, "SELECT count(*) FROM bank_statement_lines") == [(0,)]

    # A line is matched to something or it is not (matched_target), an ignore has its reason, and
    # one payment out matches at most one line.
    for extra in (
        {"match_status": "'matched'"},
        {"matched_type": "'outgoing_payment'", "matched_id": f"'{DOCUMENT}'"},
        {"match_status": "'ignored'"},
    ):
        sql, params = _line(extra, line_id="000000000000000000000000000008b1")
        with pytest.raises(IntegrityError):
            run(admin, sql, t=TENANT, s=STATEMENT, **params)
    matched = {
        "match_status": "'matched'",
        "matched_type": "'outgoing_payment'",
        "matched_id": f"'{DOCUMENT}'",
    }
    sql, params = _line(matched, line_id="000000000000000000000000000008b2")
    run(admin, sql, t=TENANT, s=STATEMENT, **params)
    sql, params = _line(matched, line_id="000000000000000000000000000008b3")
    with pytest.raises(IntegrityError):
        run(admin, sql, t=TENANT, s=STATEMENT, **params)

    # The same line is kept once per workspace (unique dedupe key).
    sql, params = _line(line_id="000000000000000000000000000008b4")
    with pytest.raises(IntegrityError):
        run(admin, sql, t=TENANT, s=STATEMENT, **{**params, "k": f"key-{LINE}"})

    command.downgrade(empty_db, PARENT)
    assert _type(url) == []
    assert _tables(url) == []
    retyped = run(admin, "SELECT document_type_code FROM documents WHERE id = :d", d=DOCUMENT)
    assert retyped == [("OTHER",)]
    forced = run(url, "SELECT relforcerowsecurity FROM pg_class WHERE relname = 'documents'")
    assert forced == [(True,)]

    command.upgrade(empty_db, REVISION)
    assert _type(url) == [(CODE, False, "financial")]
    assert len(_tables(url)) == 2
    # Deleting the stored file clears the statement's pointer (ON DELETE SET NULL), not the row.
    run(admin, "UPDATE documents SET document_type_code = :c WHERE id = :d", c=CODE, d=DOCUMENT)
    run(admin, SEED_STATEMENT, s=STATEMENT, t=TENANT, d=DOCUMENT)
    run(admin, "DELETE FROM documents WHERE id = :d", d=DOCUMENT)
    assert run(admin, "SELECT document_id FROM bank_statements WHERE id = :s", s=STATEMENT) == [
        (None,)
    ]
    command.upgrade(empty_db, "head")

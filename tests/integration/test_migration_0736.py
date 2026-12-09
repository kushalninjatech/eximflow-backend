"""Migration 0736 (#663, ADR 0724): the onboarding import tables under forced RLS, and the AI
switch `onboarding_import` added to `ai_feature_settings.feature` from its live definition. The
downgrade drops the tables, deletes the settings rows using the key, and restores the CHECK as it
was (values another branch added stay). Runs on its own fresh database (one per module): the tests
run in file order and leave it at head."""

from __future__ import annotations

import asyncio
import re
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

# The migration's parent, read from the script so the test follows a re-chain at merge.
_SCRIPT = ScriptDirectory(str(ROOT / "alembic")).get_revision("0736")
assert _SCRIPT is not None
PARENT = str(_SCRIPT.down_revision)
TENANT_A = uuid.UUID("01890000-0000-7000-8000-0000000736aa")
TENANT_B = uuid.UUID("01890000-0000-7000-8000-0000000736bb")
FEATURE = "onboarding_import"
OTHER = "some_other_branch"
TABLES = ("onboarding_imports", "onboarding_import_files", "onboarding_proposals")
CHECK = "ck_ai_feature_settings_feature_valid"

# (table, constraint name) -> the quoted literals its CHECK allows.
ENUM_CHECKS: dict[tuple[str, str], set[str]] = {
    ("onboarding_imports", "ck_onboarding_imports_status_valid"): {"open", "closed"},
    ("onboarding_import_files", "ck_onboarding_import_files_source_kind_valid"): {
        "pdf",
        "image",
        "spreadsheet",
        "tally_xml",
        "unsupported",
    },
    ("onboarding_import_files", "ck_onboarding_import_files_status_valid"): {
        "queued",
        "reading",
        "read",
        "needs_manual",
        "failed",
    },
    ("onboarding_proposals", "ck_onboarding_proposals_kind_valid"): {
        "party",
        "product",
        "company_registration",
        "company_bank_account",
        "numbering_series",
    },
    ("onboarding_proposals", "ck_onboarding_proposals_status_valid"): {
        "raw",
        "proposed",
        "merged",
        "created",
        "linked",
        "rejected",
    },
    ("onboarding_proposals", "ck_onboarding_proposals_source_valid"): {"ai", "rules", "tally"},
}
# (table, column) -> (referenced table, ON DELETE)
FOREIGN_KEYS: dict[tuple[str, str], tuple[str, str]] = {
    ("onboarding_imports", "tenant_id"): ("tenants", "c"),
    ("onboarding_import_files", "tenant_id"): ("tenants", "c"),
    ("onboarding_import_files", "onboarding_import_id"): ("onboarding_imports", "c"),
    ("onboarding_import_files", "import_id"): ("imports", "n"),
    ("onboarding_proposals", "tenant_id"): ("tenants", "c"),
    ("onboarding_proposals", "onboarding_import_id"): ("onboarding_imports", "c"),
    ("onboarding_proposals", "file_id"): ("onboarding_import_files", "n"),
    ("onboarding_proposals", "merged_into_id"): ("onboarding_proposals", "n"),
}
INDEXES: dict[str, str] = {
    "ix_onboarding_imports_tenant_created": "(tenant_id, created_at)",
    "ix_onboarding_import_files_batch_status": "(onboarding_import_id, status)",
    "ix_onboarding_proposals_batch_status_kind": "(onboarding_import_id, status, kind)",
    "ix_onboarding_proposals_batch_kind_group": "(onboarding_import_id, kind, group_key)",
    "uq_onboarding_import_files_onboarding_import_id": "(onboarding_import_id, file_sha256)",
}
COLUMNS: dict[str, dict[str, tuple[str, str]]] = {
    # column -> (data type, is_nullable)
    "onboarding_imports": {
        "name": ("character varying", "YES"),
        "status": ("character varying", "NO"),
        "home_country": ("character varying", "NO"),
        "budget_usd": ("numeric", "NO"),
        "cost_usd": ("numeric", "NO"),
        "summary": ("jsonb", "NO"),
        "closed_at": ("timestamp with time zone", "YES"),
        "last_consolidated_at": ("timestamp with time zone", "YES"),
        "version": ("integer", "NO"),
        "created_by": ("uuid", "YES"),
        "updated_by": ("uuid", "YES"),
    },
    "onboarding_import_files": {
        "ai_run_ids": ("ARRAY", "NO"),
        "facts": ("jsonb", "NO"),
        "size_bytes": ("integer", "NO"),
        "import_id": ("uuid", "YES"),
        "created_by": ("uuid", "YES"),
        "read_at": ("timestamp with time zone", "YES"),
    },
    "onboarding_proposals": {
        "values": ("jsonb", "NO"),
        "edits": ("jsonb", "NO"),
        "evidence": ("jsonb", "NO"),
        "confidence": ("numeric", "YES"),
        "edited_fields": ("ARRAY", "NO"),
        "occurrences": ("integer", "NO"),
        "updated_by": ("uuid", "YES"),
        "decided_at": ("timestamp with time zone", "YES"),
    },
}


async def _run(dsn: str, sql: str, tenant: uuid.UUID, params: dict[str, Any]) -> list[Any]:
    engine = create_async_engine(dsn)
    try:
        async with engine.begin() as conn:
            await conn.execute(text(f"SET LOCAL app.tenant_id = '{tenant}'"))
            result = await conn.execute(text(sql), params)
            return list(result.all()) if result.returns_rows else []
    finally:
        await engine.dispose()


def run(dsn: str, sql: str, tenant: uuid.UUID = TENANT_A, **params: Any) -> list[Any]:
    return asyncio.run(_run(dsn, sql, tenant, params))


def _owner(cfg: Config) -> str:
    dsn = cfg.attributes["dsn"]
    assert isinstance(dsn, SecretStr)
    return dsn.get_secret_value()


def _app(owner: str) -> str:
    return owner.replace("eximflow_owner:eximflow_owner@", "eximflow_app:eximflow_app@", 1)


def _definition(dsn: str, table: str, name: str) -> str:
    [(definition,)] = run(
        dsn,
        "SELECT pg_get_constraintdef(oid) FROM pg_constraint"
        " WHERE conname = :n AND conrelid = CAST(:t AS regclass)",
        n=name,
        t=table,
    )
    return str(definition)


def _features(dsn: str) -> set[str]:
    return set(re.findall(r"'([^']+)'", _definition(dsn, "ai_feature_settings", CHECK)))


def _widen(dsn: str, extra: str) -> None:
    """What another branch from the same parent does: add its own feature key."""
    allowed = ", ".join(f"'{v}'" for v in sorted(_features(dsn) | {extra}))
    run(dsn, f"ALTER TABLE ai_feature_settings DROP CONSTRAINT {CHECK}")
    run(
        dsn,
        f"ALTER TABLE ai_feature_settings ADD CONSTRAINT {CHECK} CHECK (feature IN ({allowed}))",
    )


def _tables(dsn: str) -> set[str]:
    rows = run(
        dsn, "SELECT tablename FROM pg_tables WHERE tablename = ANY(:names)", names=list(TABLES)
    )
    return {r[0] for r in rows}


def _tenant(dsn: str, tenant: uuid.UUID) -> None:
    run(
        dsn,
        "INSERT INTO tenants (id, name, slug, status, home_cell, country, base_currency,"
        " timezone, locale, fiscal_year_start_month, trade_roles, signatories) VALUES"
        " (:t, 'syn-onboarding', :slug, 'active', 'it-1', 'IN', 'INR', 'UTC', 'en', 4,"
        " ARRAY['exporter'], CAST('[]' AS jsonb)) ON CONFLICT (id) DO NOTHING",
        tenant,
        t=tenant,
        slug=f"syn-onb-{tenant.hex[-6:]}-{uuid.uuid4().hex[:4]}",
    )


def _batch(dsn: str, tenant: uuid.UUID) -> dict[str, uuid.UUID]:
    ids = {k: uuid.uuid4() for k in ("batch", "file", "proposal")}
    run(
        dsn,
        "INSERT INTO onboarding_imports (id, tenant_id, home_country, budget_usd)"
        " VALUES (:b, :t, 'IN', 5)",
        tenant,
        b=ids["batch"],
        t=tenant,
    )
    run(
        dsn,
        "INSERT INTO onboarding_import_files (id, tenant_id, onboarding_import_id, filename,"
        " mime_type, size_bytes, file_sha256, file_key, source_kind)"
        " VALUES (:f, :t, :b, 'invoice.pdf', 'application/pdf', 10, :sha, 'k/invoice.pdf', 'pdf')",
        tenant,
        f=ids["file"],
        t=tenant,
        b=ids["batch"],
        sha="ab" * 32,
    )
    run(
        dsn,
        "INSERT INTO onboarding_proposals (id, tenant_id, onboarding_import_id, file_id, kind,"
        " source) VALUES (:p, :t, :b, :f, 'party', 'ai')",
        tenant,
        p=ids["proposal"],
        t=tenant,
        b=ids["batch"],
        f=ids["file"],
    )
    return ids


def test_upgrade_creates_tables_and_checks(empty_db: Config) -> None:
    dsn = _owner(empty_db)
    command.upgrade(empty_db, PARENT)
    _widen(dsn, OTHER)
    before = _features(dsn)
    assert FEATURE not in before
    assert not _tables(dsn)

    command.upgrade(empty_db, "0736")

    assert _tables(dsn) == set(TABLES)
    assert _features(dsn) == before | {FEATURE}
    for table in TABLES:
        [(enabled, forced)] = run(
            dsn,
            "SELECT relrowsecurity, relforcerowsecurity FROM pg_class WHERE relname = :t",
            t=table,
        )
        assert enabled, table
        assert forced, table
    for (table, name), values in ENUM_CHECKS.items():
        assert set(re.findall(r"'([^']+)'", _definition(dsn, table, name))) == values, name
    for table, columns in COLUMNS.items():
        rows = run(
            dsn,
            "SELECT column_name, data_type, is_nullable FROM information_schema.columns"
            " WHERE table_name = :t",
            t=table,
        )
        found = {r[0]: (r[1], r[2]) for r in rows}
        for column, expected in columns.items():
            assert found[column] == expected, (table, column)
    precision = {
        (r[0], r[1]): (r[2], r[3])
        for r in run(
            dsn,
            "SELECT table_name, column_name, numeric_precision, numeric_scale"
            " FROM information_schema.columns WHERE data_type = 'numeric'"
            " AND table_name = ANY(:names)",
            names=list(TABLES),
        )
    }
    assert precision == {
        ("onboarding_imports", "budget_usd"): (18, 4),
        ("onboarding_imports", "cost_usd"): (18, 6),
        ("onboarding_import_files", "cost_usd"): (18, 6),
        ("onboarding_proposals", "confidence"): (4, 3),
    }
    fks = {
        (r[0], r[1]): (r[2], r[3])
        for r in run(
            dsn,
            "SELECT c.conrelid::regclass::text, a.attname, c.confrelid::regclass::text,"
            " c.confdeltype::text FROM pg_constraint c JOIN pg_attribute a"
            " ON a.attrelid = c.conrelid AND a.attnum = c.conkey[1]"
            " WHERE c.contype = 'f' AND c.conrelid::regclass::text = ANY(:names)",
            names=list(TABLES),
        )
    }
    assert fks == FOREIGN_KEYS
    indexes = {
        r[0]: r[1]
        for r in run(
            dsn,
            "SELECT indexname, indexdef FROM pg_indexes WHERE tablename = ANY(:names)",
            names=list(TABLES),
        )
    }
    for name, wanted in INDEXES.items():
        assert indexes[name].endswith(wanted), (name, indexes[name])
    assert "UNIQUE" in indexes["uq_onboarding_import_files_onboarding_import_id"]

    # The CHECKs refuse what the contract doesn't allow.
    _tenant(dsn, TENANT_A)
    ids = _batch(dsn, TENANT_A)
    refused = {
        "negative budget": (
            "INSERT INTO onboarding_imports (id, tenant_id, home_country, budget_usd)"
            " VALUES (gen_random_uuid(), :t, 'IN', -1)"
        ),
        "unknown status": (
            "INSERT INTO onboarding_imports (id, tenant_id, home_country, budget_usd, status)"
            " VALUES (gen_random_uuid(), :t, 'IN', 1, 'paused')"
        ),
        "empty file": (
            "INSERT INTO onboarding_import_files (id, tenant_id, onboarding_import_id, filename,"
            " mime_type, size_bytes, file_sha256, file_key, source_kind) VALUES"
            " (gen_random_uuid(), :t, :b, 'a.pdf', 'application/pdf', 0, 'cd', 'k', 'pdf')"
        ),
        "same file twice": (
            "INSERT INTO onboarding_import_files (id, tenant_id, onboarding_import_id, filename,"
            " mime_type, size_bytes, file_sha256, file_key, source_kind) VALUES"
            " (gen_random_uuid(), :t, :b, 'b.pdf', 'application/pdf', 5, :sha, 'k2', 'pdf')"
        ),
        "unknown kind": (
            "INSERT INTO onboarding_proposals (id, tenant_id, onboarding_import_id, kind, source)"
            " VALUES (gen_random_uuid(), :t, :b, 'contact', 'ai')"
        ),
        "confidence above 1": (
            "INSERT INTO onboarding_proposals (id, tenant_id, onboarding_import_id, kind, source,"
            " confidence) VALUES (gen_random_uuid(), :t, :b, 'party', 'ai', 1.5)"
        ),
        "no occurrences": (
            "INSERT INTO onboarding_proposals (id, tenant_id, onboarding_import_id, kind, source,"
            " occurrences) VALUES (gen_random_uuid(), :t, :b, 'party', 'ai', 0)"
        ),
    }
    for sql in refused.values():
        with pytest.raises(DBAPIError):
            run(dsn, sql, t=TENANT_A, b=ids["batch"], sha="ab" * 32)
    # Defaults as documented.
    [row] = run(
        dsn,
        "SELECT p.status, p.values::text, p.evidence::text, p.occurrences, p.edited_fields, f.status,"
        " f.attempts, f.ai_run_ids, i.status, i.cost_usd, i.version"
        " FROM onboarding_proposals p JOIN onboarding_import_files f ON f.id = p.file_id"
        " JOIN onboarding_imports i ON i.id = p.onboarding_import_id WHERE p.id = :p",
        p=ids["proposal"],
    )
    assert tuple(row) == ("raw", "{}", "[]", 1, [], "queued", 0, [], "open", 0, 1)


def test_feature_key_accepted(empty_db: Config) -> None:
    dsn = _owner(empty_db)
    _tenant(dsn, TENANT_A)
    run(
        dsn,
        "INSERT INTO ai_feature_settings (id, tenant_id, feature, enabled)"
        " VALUES (gen_random_uuid(), :t, :f, false)",
        t=TENANT_A,
        f=FEATURE,
    )
    with pytest.raises(DBAPIError):
        run(
            dsn,
            "INSERT INTO ai_feature_settings (id, tenant_id, feature, enabled)"
            " VALUES (gen_random_uuid(), :t, 'onboarding_imports', false)",
            t=TENANT_A,
        )
    # Forced RLS on the new tables: another tenant sees nothing, as the app role too.
    _tenant(dsn, TENANT_B)
    for table in TABLES:
        assert run(_app(dsn), f"SELECT count(*) FROM {table}", TENANT_B) == [(0,)], table
        assert run(_app(dsn), f"SELECT count(*) FROM {table}", TENANT_A)[0][0] >= 1, table


def test_downgrade_restores_previous_state(empty_db: Config) -> None:
    dsn = _owner(empty_db)
    with_feature = _features(dsn)
    assert {FEATURE, OTHER} <= with_feature
    run(
        dsn,
        "INSERT INTO ai_feature_settings (id, tenant_id, feature, enabled)"
        " VALUES (gen_random_uuid(), :t, 'purser', true)",
        TENANT_B,
        t=TENANT_B,
    )

    command.downgrade(empty_db, PARENT)

    assert not _tables(dsn)
    assert _features(dsn) == with_feature - {FEATURE}
    assert OTHER in _features(dsn)
    # The settings row using the key went; the other workspace's row stayed.
    assert run(dsn, "SELECT feature FROM ai_feature_settings", TENANT_A) == []
    assert run(dsn, "SELECT feature FROM ai_feature_settings", TENANT_B) == [("purser",)]

    command.upgrade(empty_db, "head")
    assert _tables(dsn) == set(TABLES)
    assert FEATURE in _features(dsn)

"""Migration 0324 (#179, ADR 0080 amendment): `ai_suggestions` under forced RLS with its CHECKs, the
AI switch `compliance_assist` added to `ai_feature_settings.feature` from its live definition, and
the twins' document types (global and pack-scoped). The downgrade drops the table, deletes the
settings rows using the key, restores the CHECK as it was (values another branch added stay) and
removes exactly the new document types. Runs on its own fresh database (one per module): the tests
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

_SCRIPT = ScriptDirectory(str(ROOT / "alembic")).get_revision("0324")
assert _SCRIPT is not None
PARENT = str(_SCRIPT.down_revision)
TENANT_A = uuid.UUID("01890000-0000-7000-8000-0000000324aa")
TENANT_B = uuid.UUID("01890000-0000-7000-8000-0000000324bb")
FEATURE = "compliance_assist"
OTHER = "some_other_branch"
TABLE = "ai_suggestions"
CHECK = "ck_ai_feature_settings_feature_valid"
GLOBAL_TYPES = {
    "SPEC",
    "PRODUCT_CERT",
    "KYC_ID",
    "KYC_REGISTRATION",
    "KYC_ADDRESS",
    "SUPPLIER_BILL",
    "VENDOR_BILL",
    "DEAL_CONFIRMATION",
    "GUARANTEE",
    "INSURER_LIMIT",
    "BANK_DISCREPANCY",
}
PACK_TYPES = {
    "BOE_IN": "IN",
    "CUSTOMS_DRAFT_IN": "IN",
    "PROCEEDS_CERT_IN": "IN",
    "BOE_AE": "AE",
    "CUSTOMS_DRAFT_AE": "AE",
    "CUSTOMS_DRAFT_EU": "EU",
}
NEW_TYPES = GLOBAL_TYPES | set(PACK_TYPES)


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


def _has_table(dsn: str) -> bool:
    return bool(run(dsn, "SELECT 1 FROM pg_tables WHERE tablename = :t", t=TABLE))


def _types(dsn: str) -> dict[str, tuple[str, bool, list[str]]]:
    rows = run(
        dsn,
        "SELECT code, pack_code, we_generate, expected_fields FROM document_types"
        " WHERE code = ANY(:c)",
        c=sorted(NEW_TYPES),
    )
    return {r[0]: (r[1], r[2], list(r[3])) for r in rows}


def _tenant(dsn: str, tenant: uuid.UUID) -> None:
    run(
        dsn,
        "INSERT INTO tenants (id, name, slug, status, home_cell, country, base_currency,"
        " timezone, locale, fiscal_year_start_month, trade_roles, signatories) VALUES"
        " (:t, 'syn-suggestions', :slug, 'active', 'it-1', 'IN', 'INR', 'UTC', 'en', 4,"
        " ARRAY['exporter'], CAST('[]' AS jsonb)) ON CONFLICT (id) DO NOTHING",
        tenant,
        t=tenant,
        slug=f"syn-sug-{tenant.hex[-6:]}-{uuid.uuid4().hex[:4]}",
    )


INSERT = (
    "INSERT INTO ai_suggestions (id, tenant_id, subject_type, subject_id, field,"
    " suggested_value, evidence, confidence, job{extra_cols}) VALUES (gen_random_uuid(), :t,"
    " 'party', gen_random_uuid(), 'hs_code', '\"0904.11\"', {evidence}, {confidence},"
    " 'export_control_suggest'{extra_vals})"
)


def _insert(
    evidence: str = '\'[{"quote": "x"}]\'',
    confidence: str = "0.75",
    extra_cols: str = "",
    extra_vals: str = "",
) -> str:
    return INSERT.format(
        evidence=evidence, confidence=confidence, extra_cols=extra_cols, extra_vals=extra_vals
    )


def test_upgrade_creates_the_table_switch_and_types(empty_db: Config) -> None:
    dsn = _owner(empty_db)
    command.upgrade(empty_db, PARENT)
    _widen(dsn, OTHER)
    before = _features(dsn)
    assert FEATURE not in before
    assert not _has_table(dsn)
    assert _types(dsn) == {}

    command.upgrade(empty_db, "0324")

    assert _has_table(dsn)
    assert _features(dsn) == before | {FEATURE}
    [(enabled, forced)] = run(
        dsn,
        "SELECT relrowsecurity, relforcerowsecurity FROM pg_class WHERE relname = :t",
        t=TABLE,
    )
    assert enabled
    assert forced
    statuses = set(
        re.findall(r"'([^']+)'", _definition(dsn, TABLE, "ck_ai_suggestions_status_valid"))
    )
    assert statuses == {"open", "accepted", "dismissed", "superseded"}
    [(precision, scale)] = run(
        dsn,
        "SELECT numeric_precision, numeric_scale FROM information_schema.columns"
        " WHERE table_name = :t AND column_name = 'confidence'",
        t=TABLE,
    )
    assert (precision, scale) == (5, 4)

    types = _types(dsn)
    assert set(types) == NEW_TYPES
    for code, (pack, generated, fields) in types.items():
        assert pack == PACK_TYPES.get(code, "_global"), code
        assert generated is False, code
        assert fields, code
    # Expected fields are canonical keys only.
    dangling = run(
        dsn,
        "SELECT t.code, f FROM document_types t, unnest(t.expected_fields) f"
        " WHERE t.code = ANY(:c) AND f NOT IN (SELECT key FROM canonical_fields)",
        c=sorted(NEW_TYPES),
    )
    assert dangling == []

    # The CHECKs refuse what the contract doesn't allow.
    _tenant(dsn, TENANT_A)
    run(dsn, _insert(), t=TENANT_A)
    refused = {
        "no evidence": _insert(evidence="'[]'"),
        "evidence not a list": _insert(evidence='\'{"quote": "x"}\''),
        "confidence above 1": _insert(confidence="1.5"),
        "negative confidence": _insert(confidence="-0.1"),
        "a clear status": _insert(extra_cols=", status", extra_vals=", 'cleared'"),
        "a final status": _insert(extra_cols=", status", extra_vals=", 'final'"),
        "accepted without a decision time": _insert(
            extra_cols=", status", extra_vals=", 'accepted'"
        ),
        "open with a decision time": _insert(extra_cols=", decided_at", extra_vals=", now()"),
    }
    for sql in refused.values():
        with pytest.raises(DBAPIError):
            run(dsn, sql, t=TENANT_A)
    [(status,)] = run(dsn, "SELECT status FROM ai_suggestions")
    assert status == "open"


def test_switch_accepted_and_rls_isolates(empty_db: Config) -> None:
    dsn = _owner(empty_db)
    run(
        dsn,
        "INSERT INTO ai_feature_settings (id, tenant_id, feature, enabled)"
        " VALUES (gen_random_uuid(), :t, :f, false)",
        t=TENANT_A,
        f=FEATURE,
    )
    _tenant(dsn, TENANT_B)
    assert run(_app(dsn), f"SELECT count(*) FROM {TABLE}", TENANT_B) == [(0,)]
    assert run(_app(dsn), f"SELECT count(*) FROM {TABLE}", TENANT_A) == [(1,)]
    # The app role can't write a row into another workspace.
    with pytest.raises(DBAPIError):
        run(_app(dsn), _insert(), TENANT_B, t=TENANT_A)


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
    # A stored document of a new type survives the downgrade as `OTHER`.
    document = uuid.uuid4()
    run(
        dsn,
        "INSERT INTO documents (id, tenant_id, lineage_id, version, is_current, document_type_code,"
        " source, status, storage_key, sha256, mime_type, size_bytes, original_filename,"
        " render_status) VALUES (:d, :t, :d, 1, true, 'BOE_IN', 'received', 'issued',"
        " 'syn/0324.pdf', repeat('a', 64), 'application/pdf', 1, 'boe.pdf', 'ready')",
        d=document,
        t=TENANT_A,
    )
    [(others,)] = run(
        dsn, "SELECT count(*) FROM document_types WHERE code <> ALL(:c)", c=sorted(NEW_TYPES)
    )

    command.downgrade(empty_db, PARENT)

    assert not _has_table(dsn)
    assert _features(dsn) == with_feature - {FEATURE}
    assert OTHER in _features(dsn)
    assert run(dsn, "SELECT feature FROM ai_feature_settings", TENANT_A) == []
    assert run(dsn, "SELECT feature FROM ai_feature_settings", TENANT_B) == [("purser",)]
    assert _types(dsn) == {}
    assert run(dsn, "SELECT count(*) FROM document_types") == [(others,)]
    assert run(
        dsn, "SELECT document_type_code FROM documents WHERE id = :d", TENANT_A, d=document
    ) == [("OTHER",)]

    command.upgrade(empty_db, "head")
    assert _has_table(dsn)
    assert FEATURE in _features(dsn)
    assert set(_types(dsn)) == NEW_TYPES

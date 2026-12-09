"""Migration 0611 (#631, ADR 0130 §3): `approvals.entity_id` is filled from the record the approval
is about (a shipment's entity; a document's shipment's; a desk case's), a Purser quotation takes the
workspace's default entity, and a workspace-level approval (a rule) stays NULL; two workspaces, so
the backfill sees every tenant's rows under FORCE RLS. The column stays nullable, with its foreign
key and index. The downgrade drops them and keeps every row; upgrade → downgrade → upgrade
succeeds. Runs on its own fresh database, synthetic data only."""

from __future__ import annotations

import asyncio
import json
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

REVISION = "0611"
# The migration's parent, read from the script so the test follows a re-chain at merge.
_SCRIPT = ScriptDirectory(str(ROOT / "alembic")).get_revision(REVISION)
assert _SCRIPT is not None
PARENT = str(_SCRIPT.down_revision)
TENANT_A = uuid.UUID("01890000-0000-7000-8000-0000000611aa")
TENANT_B = uuid.UUID("01890000-0000-7000-8000-0000000611bb")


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


def _tenant(dsn: str, tenant: uuid.UUID) -> None:
    run(
        dsn,
        "INSERT INTO tenants (id, name, slug, status, home_cell, country, base_currency,"
        " timezone, locale, fiscal_year_start_month, trade_roles, signatories) VALUES"
        " (:t, 'syn-hk', :slug, 'active', 'it-1', 'HK', 'HKD', 'UTC', 'en', 4,"
        " ARRAY['trader'], CAST('[]' AS jsonb))",
        tenant,
        t=tenant,
        slug=f"syn-hk-{tenant.hex[-6:]}",
    )


def _entity(dsn: str, tenant: uuid.UUID, code: str) -> uuid.UUID:
    entity = uuid.uuid4()
    run(
        dsn,
        "INSERT INTO legal_entities (id, tenant_id, code, legal_name, country, base_currency,"
        " timezone, fiscal_year_start_month, is_default, version)"
        " VALUES (:id, :t, :code, :name, 'HK', 'HKD', 'UTC', 4, false, 1)",
        tenant,
        id=entity,
        t=tenant,
        code=code,
        name=f"Synthetic {code} Trading Ltd",
    )
    return entity


def _shipment(dsn: str, tenant: uuid.UUID, entity: uuid.UUID) -> uuid.UUID:
    party, shipment = uuid.uuid4(), uuid.uuid4()
    run(
        dsn,
        "INSERT INTO parties (id, tenant_id, legal_name, roles, country, tax_ids, email_domains,"
        " is_active, version) VALUES (:p, :t, 'Synthetic Buyer Ltd', ARRAY['customer'], 'US',"
        " CAST('[]' AS jsonb), ARRAY[]::varchar[], true, 1)",
        tenant,
        p=party,
        t=tenant,
    )
    run(
        dsn,
        "INSERT INTO shipments (id, tenant_id, entity_id, ref, trade_direction, customer_id, mode,"
        " origin_country, destination_country, incoterm, payment_method, is_fcl, status,"
        " ops_state, documents_state, money_state, regulatory_state, phase, risk_level,"
        " risk_reasons, open_blocking_discrepancies, payment_overdue, version) VALUES"
        " (:s, :t, :e, :ref, 'export', :p, 'sea', 'CN', 'US', 'FOB', 'lc_sight', true,"
        " 'open', 'planning', 'not_started', 'not_invoiced', 'not_started', 'planning',"
        " 'on_track', CAST('[]' AS jsonb), 0, false, 1)",
        tenant,
        s=shipment,
        t=tenant,
        e=entity,
        p=party,
        ref=f"SHP-SYN-{shipment.hex[:6]}",
    )
    return shipment


def _document(dsn: str, tenant: uuid.UUID, shipment: uuid.UUID) -> uuid.UUID:
    document = uuid.uuid4()
    [(code,)] = run(dsn, "SELECT code FROM document_types ORDER BY code LIMIT 1", tenant)
    run(
        dsn,
        "INSERT INTO documents (id, tenant_id, lineage_id, version, is_current,"
        " document_type_code, source, status, storage_key, sha256, mime_type, size_bytes,"
        " original_filename, render_status, shipment_id) VALUES (:d, :t, :d, 1, true, :c,"
        " 'received', 'issued', 'syn/0611.pdf', repeat('a', 64), 'application/pdf', 1,"
        " 'syn-0611.pdf', 'ready', :s)",
        tenant,
        d=document,
        t=tenant,
        c=code,
        s=shipment,
    )
    return document


def _case(dsn: str, tenant: uuid.UUID, entity: uuid.UUID) -> uuid.UUID:
    case = uuid.uuid4()
    run(
        dsn,
        "INSERT INTO desk_cases (id, tenant_id, desk, subject_type, subject_id, entity_id,"
        " status, open_items, version) VALUES (:id, :t, 'logistics', 'requirement', :sid, :e,"
        " 'active', CAST('[]' AS jsonb), 1)",
        tenant,
        id=case,
        t=tenant,
        sid=uuid.uuid4(),
        e=entity,
    )
    return case


def _approval(
    dsn: str,
    tenant: uuid.UUID,
    *,
    action: str = "send_message",
    subject_type: str | None = None,
    subject_id: uuid.UUID | None = None,
    payload: dict[str, Any] | None = None,
    desk_case: uuid.UUID | None = None,
) -> uuid.UUID:
    aid = uuid.uuid4()
    run(
        dsn,
        "INSERT INTO approvals (id, tenant_id, automation, action_type, summary, subject_type,"
        " subject_id, recipient_contact_ids, recipient_class, first_contact, payload, reasoning,"
        " risk_flags, scan_findings, inbound_excerpts, route, route_reason, status, version,"
        " desk_case_id)"
        " VALUES (:id, :t, 'purser', :act, 'Synthetic proposal', :st, :sid,"
        " CAST('{}' AS uuid[]), 'customer', false, CAST(:payload AS jsonb),"
        " CAST('{}' AS jsonb), CAST('{}' AS varchar[]), CAST('[]' AS jsonb),"
        " CAST('{}' AS text[]), 'require_approval', 'no_policy', 'pending', 1, :case)",
        tenant,
        id=aid,
        t=tenant,
        act=action,
        st=subject_type,
        sid=subject_id,
        payload=json.dumps(payload or {"subject": "Hello", "body": "Synthetic"}),
        case=desk_case,
    )
    return aid


def _entity_of(dsn: str, tenant: uuid.UUID, approval: uuid.UUID) -> uuid.UUID | None:
    [(entity,)] = run(dsn, "SELECT entity_id FROM approvals WHERE id = :id", tenant, id=approval)
    assert entity is None or isinstance(entity, uuid.UUID)
    return entity


def _default(dsn: str, tenant: uuid.UUID) -> uuid.UUID:
    [(entity,)] = run(
        dsn,
        "SELECT id FROM legal_entities WHERE tenant_id = :t AND is_default",
        tenant,
        t=tenant,
    )
    assert isinstance(entity, uuid.UUID)
    return entity


def _shape(dsn: str) -> dict[str, Any]:
    nullable = run(
        dsn,
        "SELECT is_nullable FROM information_schema.columns"
        " WHERE table_name = 'approvals' AND column_name = 'entity_id'",
    )
    fk = run(
        dsn,
        "SELECT CAST(confdeltype AS text) FROM pg_constraint"
        " WHERE conname = 'fk_approvals_entity_id_legal_entities'",
    )
    index = run(dsn, "SELECT to_regclass('ix_approvals_entity_id') IS NOT NULL")
    return {
        "nullable": [r[0] for r in nullable],
        "fk": [r[0] for r in fk],
        "index": bool(index[0][0]),
    }


def _count(dsn: str, tenant: uuid.UUID) -> int:
    [(n,)] = run(dsn, "SELECT count(*) FROM approvals", tenant)
    return int(n)


QUOTATION = {"document_kind": "quotation", "currency": "USD", "lines": [], "total": "10"}


def test_backfill_constraints_and_round_trip(empty_db: Config) -> None:
    secret = empty_db.attributes["dsn"]
    assert isinstance(secret, SecretStr)
    dsn = secret.get_secret_value()
    command.upgrade(empty_db, PARENT)

    # Workspace A: a shipment and a desk case in a second entity, a document on that shipment;
    # approvals about each, a Purser quotation, a rule and one about a record that doesn't
    # exist. Workspace B: a quotation only (its default entity is made from the tenants row).
    _tenant(dsn, TENANT_A)
    _tenant(dsn, TENANT_B)
    other = _entity(dsn, TENANT_A, "KLN")
    shipment = _shipment(dsn, TENANT_A, other)
    document = _document(dsn, TENANT_A, shipment)
    case = _case(dsn, TENANT_A, other)
    on_shipment = _approval(dsn, TENANT_A, subject_type="shipment", subject_id=shipment)
    on_document = _approval(
        dsn, TENANT_A, action="finalize_document", subject_type="document", subject_id=document
    )
    on_case = _approval(dsn, TENANT_A, desk_case=case)
    quote_a = _approval(
        dsn,
        TENANT_A,
        action="change_buyer_commitment",
        subject_type="party",
        subject_id=uuid.uuid4(),
        payload=QUOTATION,
    )
    rule = _approval(
        dsn,
        TENANT_A,
        action="adopt_rule",
        subject_type="rule_suggestion",
        subject_id=uuid.uuid4(),
        payload={"title": "Synthetic rule"},
    )
    unknown = _approval(dsn, TENANT_A, subject_type="invoice", subject_id=uuid.uuid4())
    quote_b = _approval(dsn, TENANT_B, action="change_buyer_commitment", payload=QUOTATION)

    command.upgrade(empty_db, REVISION)
    assert _entity_of(dsn, TENANT_A, on_shipment) == other
    assert _entity_of(dsn, TENANT_A, on_document) == other
    assert _entity_of(dsn, TENANT_A, on_case) == other
    assert _entity_of(dsn, TENANT_A, quote_a) == _default(dsn, TENANT_A) != other
    assert _entity_of(dsn, TENANT_A, rule) is None
    assert _entity_of(dsn, TENANT_A, unknown) is None
    assert _entity_of(dsn, TENANT_B, quote_b) == _default(dsn, TENANT_B)
    assert _shape(dsn) == {"nullable": ["YES"], "fk": ["r"], "index": True}
    # FORCE RLS is back on every table the backfill touched.
    names = ["approvals", "legal_entities", "shipments", "documents", "desk_cases", "invoices"]
    forced = run(
        dsn,
        "SELECT relname FROM pg_class WHERE relname = ANY(:names) AND relforcerowsecurity",
        names=names,
    )
    assert len(forced) == len(names)

    command.downgrade(empty_db, PARENT)
    assert _shape(dsn) == {"nullable": [], "fk": [], "index": False}
    assert _count(dsn, TENANT_A) == 6
    assert _count(dsn, TENANT_B) == 1

    command.upgrade(empty_db, "head")
    assert _entity_of(dsn, TENANT_A, on_shipment) == other
    assert _entity_of(dsn, TENANT_A, rule) is None
    assert _shape(dsn) == {"nullable": ["YES"], "fk": ["r"], "index": True}

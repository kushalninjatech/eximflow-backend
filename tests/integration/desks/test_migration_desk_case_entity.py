"""Migration 0602 (#602, ADR 0130): `desk_cases.entity_id` is filled from the case's record
(another entity than the default here), else the workspace's default entity (in two workspaces,
so the backfill sees every tenant's rows under FORCE RLS); it is then NOT NULL with its foreign
key, index and `set_entity_id()` trigger. The downgrade removes those and keeps every row; upgrade
→ downgrade → upgrade succeeds. Runs on its own fresh database, synthetic data only."""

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

REVISION = "0602"
# The migration's parent, read from the script so the test follows a re-chain at merge.
_SCRIPT = ScriptDirectory(str(ROOT / "alembic")).get_revision(REVISION)
assert _SCRIPT is not None
PARENT = str(_SCRIPT.down_revision)
TENANT_A = uuid.UUID("01890000-0000-7000-8000-0000000602aa")
TENANT_B = uuid.UUID("01890000-0000-7000-8000-0000000602bb")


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
        " (:s, :t, :e, 'SHP-SYN-602', 'export', :p, 'sea', 'CN', 'US', 'FOB', 'lc_sight', true,"
        " 'open', 'planning', 'not_started', 'not_invoiced', 'not_started', 'planning',"
        " 'on_track', CAST('[]' AS jsonb), 0, false, 1)",
        tenant,
        s=shipment,
        t=tenant,
        e=entity,
        p=party,
    )
    return shipment


def _case(dsn: str, tenant: uuid.UUID, subject_type: str, subject_id: uuid.UUID) -> uuid.UUID:
    case = uuid.uuid4()
    run(
        dsn,
        "INSERT INTO desk_cases (id, tenant_id, desk, subject_type, subject_id, status,"
        " open_items, version) VALUES (:id, :t, 'logistics', :st, :sid, 'active',"
        " CAST('[]' AS jsonb), 1)",
        tenant,
        id=case,
        t=tenant,
        st=subject_type,
        sid=subject_id,
    )
    return case


def _entity_of(dsn: str, tenant: uuid.UUID, case: uuid.UUID) -> uuid.UUID:
    [(entity,)] = run(dsn, "SELECT entity_id FROM desk_cases WHERE id = :id", tenant, id=case)
    assert isinstance(entity, uuid.UUID)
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
        " WHERE table_name = 'desk_cases' AND column_name = 'entity_id'",
    )
    fk = run(
        dsn,
        "SELECT CAST(confdeltype AS text) FROM pg_constraint"
        " WHERE conname = 'fk_desk_cases_entity_id_legal_entities'",
    )
    index = run(dsn, "SELECT to_regclass('ix_desk_cases_entity_id') IS NOT NULL")
    trigger = run(
        dsn,
        "SELECT 1 FROM pg_trigger WHERE tgname = 'trg_desk_cases_entity'"
        " AND tgrelid = CAST('desk_cases' AS regclass)",
    )
    return {
        "nullable": [r[0] for r in nullable],
        "fk": [r[0] for r in fk],
        "index": bool(index[0][0]),
        "trigger": bool(trigger),
    }


def _count(dsn: str, tenant: uuid.UUID) -> int:
    [(n,)] = run(dsn, "SELECT count(*) FROM desk_cases", tenant)
    return int(n)


def test_backfill_constraints_and_round_trip(empty_db: Config) -> None:
    secret = empty_db.attributes["dsn"]
    assert isinstance(secret, SecretStr)
    dsn = secret.get_secret_value()
    command.upgrade(empty_db, PARENT)

    # Workspace A: a shipment in a second entity with a case on it, and a case on an unknown
    # record. Workspace B: only a case on an unknown record (its default entity comes from the
    # tenants row when the migration runs).
    _tenant(dsn, TENANT_A)
    _tenant(dsn, TENANT_B)
    other = _entity(dsn, TENANT_A, "KLN")
    shipment = _shipment(dsn, TENANT_A, other)
    on_shipment = _case(dsn, TENANT_A, "shipment", shipment)
    unknown_a = _case(dsn, TENANT_A, "shipment", uuid.uuid4())
    unknown_b = _case(dsn, TENANT_B, "invoice", uuid.uuid4())
    # A case naming workspace A's shipment from workspace B takes B's default, never A's entity.
    foreign_b = _case(dsn, TENANT_B, "shipment", shipment)

    command.upgrade(empty_db, REVISION)
    assert _entity_of(dsn, TENANT_A, on_shipment) == other
    assert _entity_of(dsn, TENANT_A, unknown_a) == _default(dsn, TENANT_A) != other
    assert _entity_of(dsn, TENANT_B, unknown_b) == _default(dsn, TENANT_B)
    assert _entity_of(dsn, TENANT_B, foreign_b) == _default(dsn, TENANT_B)
    assert _shape(dsn) == {"nullable": ["NO"], "fk": ["r"], "index": True, "trigger": True}
    # The trigger fills a new row without an entity with the workspace default.
    fresh = _case(dsn, TENANT_A, "requirement", uuid.uuid4())
    assert _entity_of(dsn, TENANT_A, fresh) == _default(dsn, TENANT_A)
    # FORCE RLS is back on every table the backfill touched.
    forced = run(
        dsn,
        "SELECT relname FROM pg_class WHERE relname = ANY(:names) AND relforcerowsecurity",
        names=["desk_cases", "legal_entities", "shipments", "invoices", "requirements"],
    )
    assert len(forced) == 5

    command.downgrade(empty_db, PARENT)
    assert _shape(dsn) == {"nullable": [], "fk": [], "index": False, "trigger": False}
    assert _count(dsn, TENANT_A) == 3
    assert _count(dsn, TENANT_B) == 2

    command.upgrade(empty_db, "head")
    assert _entity_of(dsn, TENANT_A, on_shipment) == other
    assert _entity_of(dsn, TENANT_A, fresh) == _default(dsn, TENANT_A)
    assert _shape(dsn)["trigger"] is True

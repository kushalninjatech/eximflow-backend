"""Migration 0052 (ADRs 0090-0093) with data: container numbers are unique among live containers
only; `manual` is added to the values the live `rules_source` CHECK allows (another branch's
values survive) and the downgrade removes only it; the downgrade deletes what the parent can't
represent (archived containers, manual requirement rows) and keeps the rest. Runs on its own fresh
database, seeded as the superuser (RLS is FORCEd).
"""

from __future__ import annotations

import asyncio
import re
import uuid
from collections.abc import Iterator
from datetime import UTC, datetime
from typing import Any

import pytest
from alembic import command
from alembic.config import Config
from alembic.script import ScriptDirectory
from pydantic import SecretStr
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import create_async_engine

from app.core.config import Settings
from tests.integration.test_migrations import ROOT, _admin, _with_db

T0 = datetime(2026, 11, 1, tzinfo=UTC)
TENANT = uuid.uuid4()
PARENT = (
    ScriptDirectory.from_config(Config(str(ROOT / "alembic.ini")))
    .get_revision("0052")
    .down_revision
)
CHECK = "ck_shipment_doc_requirements_rules_source_valid"


@pytest.fixture(scope="module")
def db(stack_settings: Settings) -> Iterator[tuple[Config, str]]:
    name = f"mig0052_{uuid.uuid4().hex[:8]}"
    superuser = _with_db(
        stack_settings.postgres_migrate_dsn,
        user="postgres",
        password="postgres",
        database="postgres",
    )
    asyncio.run(_admin(superuser, f"CREATE DATABASE {name} OWNER eximflow_owner"))
    target_super = _with_db(
        stack_settings.postgres_migrate_dsn, user="postgres", password="postgres", database=name
    )
    asyncio.run(
        _admin(
            target_super,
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
    yield cfg, target_super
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


def _seed(dsn: str) -> dict[str, uuid.UUID]:
    run(
        dsn,
        "INSERT INTO tenants (id, name, slug, status, home_cell, country, base_currency,"
        " timezone, locale, fiscal_year_start_month, trade_roles) VALUES (:id, 'Synthetic IN',"
        " :slug, 'active', 'local', 'IN', 'USD', 'UTC', 'en', 4, '{}')",
        id=TENANT,
        slug=f"synthetic-{TENANT.hex[:8]}",
    )
    party, shipment = uuid.uuid4(), uuid.uuid4()
    run(
        dsn,
        "INSERT INTO parties (id, tenant_id, legal_name, roles, country, tax_ids, email_domains,"
        " is_active, version) VALUES (:id, :t, 'Synthetic Buyer', '{customer}', 'DE', '{}',"
        " '{}', true, 1)",
        id=party,
        t=TENANT,
    )
    run(
        dsn,
        "INSERT INTO shipments (id, tenant_id, ref, trade_direction, customer_id, mode,"
        " destination_country, incoterm, payment_method, is_fcl, status, ops_state,"
        " documents_state, money_state, regulatory_state, phase, risk_level, risk_reasons,"
        " open_blocking_discrepancies, payment_overdue, version, forwarder_id, freight_terms,"
        " insurance_responsibility) VALUES (:id, :t, 'EXP-0001', 'export', :p, 'sea', 'DE',"
        " 'FOB', 'advance', true, 'open', 'planning', 'not_started', 'not_invoiced',"
        " 'not_started', 'planning', 'on_track', '[]', 0, false, 1, :p, 'collect', 'buyer')",
        id=shipment,
        t=TENANT,
        p=party,
    )
    ids = {"live": uuid.uuid4(), "archived": uuid.uuid4()}
    for key, archived in (("archived", T0), ("live", None)):
        run(
            dsn,
            "INSERT INTO containers (id, tenant_id, shipment_id, container_number, seal_numbers,"
            " is_reefer, archived_at) VALUES (:id, :t, :s, 'CSQU3054383', '{}', false, :a)",
            id=ids[key],
            t=TENANT,
            s=shipment,
            a=archived,
        )
    for code, source in (("COA", "manual"), ("CI", "starter")):
        run(
            dsn,
            "INSERT INTO shipment_doc_requirements (id, tenant_id, shipment_id,"
            " document_type_code, name, provider, needed_by_stage, level, reasons, notes,"
            " sources, depends_on, rules_source, is_required, status, computed_at,"
            " added_manually) VALUES (:id, :t, :s, :code, :code, 'us', 'docs', 'mandatory',"
            " '[]', '[]', '[]', '[]', :src, true, 'missing', :at, :manual)",
            id=uuid.uuid4(),
            t=TENANT,
            s=shipment,
            code=code,
            src=source,
            at=T0,
            manual=source == "manual",
        )
    ids["shipment"] = shipment
    return ids


def _rules_sources(dsn: str) -> set[str]:
    [(definition,)] = run(
        dsn,
        "SELECT pg_get_constraintdef(oid) FROM pg_constraint WHERE conname = :n",
        n=CHECK,
    )
    return set(re.findall(r"'([^']+)'", str(definition)))


def test_0052_round_trip_with_data(db: tuple[Config, str]) -> None:
    cfg, dsn = db
    assert isinstance(PARENT, str)
    command.upgrade(cfg, PARENT)
    # Another branch added a value from the same parent.
    run(dsn, f"ALTER TABLE shipment_doc_requirements DROP CONSTRAINT {CHECK}")
    run(
        dsn,
        f"ALTER TABLE shipment_doc_requirements ADD CONSTRAINT {CHECK}"
        " CHECK (rules_source IN ('tenant', 'starter', 'other_branch'))",
    )
    before = _rules_sources(dsn)
    command.upgrade(cfg, "0052")
    assert _rules_sources(dsn) == before | {"manual"}
    ids = _seed(dsn)
    # A second live container with that number is refused.
    with pytest.raises(IntegrityError):
        run(
            dsn,
            "INSERT INTO containers (id, tenant_id, shipment_id, container_number, seal_numbers,"
            " is_reefer) VALUES (:id, :t, :s, 'CSQU3054383', '{}', false)",
            id=uuid.uuid4(),
            t=TENANT,
            s=ids["shipment"],
        )
    command.downgrade(cfg, PARENT)
    assert _rules_sources(dsn) == before
    containers = run(dsn, "SELECT id FROM containers")
    assert [r[0] for r in containers] == [ids["live"]]
    codes = run(dsn, "SELECT document_type_code FROM shipment_doc_requirements")
    assert [r[0] for r in codes] == ["CI"]
    tables = {r[0] for r in run(dsn, "SELECT tablename FROM pg_tables WHERE schemaname = 'public'")}
    assert not tables & {"vgm_declarations", "packing_lists", "transport_documents"}
    command.upgrade(cfg, "head")
    assert run(dsn, "SELECT count(*) FROM containers")[0][0] == 1

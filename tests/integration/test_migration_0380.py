"""Migration 0380 (#38, ADR 0301): existing sales orders, purchase orders and shipments become
`direct`; the CHECK allows only the four flows; the downgrade removes the columns and their
constraints and the upgrade runs again. Runs on its own fresh database, so the shared test
database is never touched."""

from __future__ import annotations

import asyncio
import uuid
from collections.abc import Iterator

import pytest
from alembic import command
from alembic.config import Config
from pydantic import SecretStr
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import create_async_engine

from app.core.config import Settings
from tests.integration.test_migrations import ROOT, _admin, _with_db

TABLES = ("sales_orders", "purchase_orders", "shipments")
PARENT = "0461"


@pytest.fixture(scope="module")
def db(stack_settings: Settings) -> Iterator[tuple[Config, str]]:
    """(alembic config as the owner, the superuser DSN: rows are inserted around RLS)."""
    name = f"mig0380_{uuid.uuid4().hex[:8]}"
    dsn = stack_settings.postgres_migrate_dsn
    superuser = ("postgres", "postgres")  # the container's superuser (synthetic test stack)

    def at(database: str, role: tuple[str, str] = superuser) -> str:
        return _with_db(dsn, user=role[0], password=role[1], database=database)

    asyncio.run(_admin(at("postgres"), f"CREATE DATABASE {name} OWNER eximflow_owner"))
    asyncio.run(
        _admin(
            at(name),
            "ALTER SCHEMA public OWNER TO eximflow_owner",
            "GRANT USAGE ON SCHEMA public TO eximflow_app",
            "REVOKE CREATE ON SCHEMA public FROM PUBLIC",
        )
    )
    cfg = Config(str(ROOT / "alembic.ini"))
    cfg.attributes["dsn"] = SecretStr(at(name, ("eximflow_owner", "eximflow_owner")))
    yield cfg, at(name)
    asyncio.run(_admin(at("postgres"), f"DROP DATABASE IF EXISTS {name} WITH (FORCE)"))


async def _rows(dsn: str, sql: str) -> list[tuple[object, ...]]:
    engine = create_async_engine(dsn)
    try:
        async with engine.connect() as conn:
            return [tuple(r) for r in (await conn.execute(text(sql))).all()]
    finally:
        await engine.dispose()


def _seed(tenant: str, party: str) -> list[str]:
    """One synthetic workspace with a sales order, a purchase order and a shipment."""
    return [
        "INSERT INTO tenants (id, name, slug, status, home_cell, country, base_currency, "
        "timezone, locale, fiscal_year_start_month, trade_roles, signatories) VALUES "
        f"('{tenant}', 'syn-hk', 'syn-hk-{tenant[:8]}', 'active', 'it-1', 'HK', 'HKD', 'UTC', "
        "'en', 4, ARRAY['trader'], '[]'::jsonb)",
        "INSERT INTO parties (id, tenant_id, legal_name, roles, country, tax_ids, email_domains, "
        "is_active, version) VALUES "
        f"('{party}', '{tenant}', 'Synthetic Buyer Ltd', ARRAY['customer', 'supplier'], 'US', "
        "'[]'::jsonb, ARRAY[]::varchar[], true, 1)",
        "INSERT INTO sales_orders (id, tenant_id, ref, status, trade_direction, customer_id, "
        "currency, insurance_cover_pct, pricing_status, pricing_missing, version) VALUES "
        f"(gen_random_uuid(), '{tenant}', 'SO-SYN-1', 'draft', 'export', '{party}', 'USD', 110, "
        "'incomplete', ARRAY[]::varchar[], 1)",
        "INSERT INTO purchase_orders (id, tenant_id, ref, status, trade_direction, supplier_id, "
        "order_date, currency, insurance_cover_pct, pricing_status, pricing_missing, version) "
        f"VALUES (gen_random_uuid(), '{tenant}', 'PO-SYN-1', 'draft', 'export', '{party}', "
        "'2026-12-01', 'USD', 110, 'incomplete', ARRAY[]::varchar[], 1)",
        "INSERT INTO shipments (id, tenant_id, ref, trade_direction, customer_id, mode, "
        "origin_country, destination_country, incoterm, payment_method, is_fcl, status, "
        "ops_state, documents_state, money_state, regulatory_state, phase, risk_level, "
        "risk_reasons, open_blocking_discrepancies, payment_overdue, version) VALUES "
        f"(gen_random_uuid(), '{tenant}', 'SHP-SYN-1', 'export', '{party}', 'sea', 'CN', 'US', "
        "'FOB', 'lc_sight', true, 'open', 'planning', 'not_started', 'not_invoiced', "
        "'not_started', 'planning', 'on_track', '[]'::jsonb, 0, false, 1)",
    ]


def _columns(dsn: str) -> list[tuple[object, ...]]:
    return asyncio.run(
        _rows(
            dsn,
            "SELECT table_name, is_nullable, column_default, character_maximum_length "
            "FROM information_schema.columns WHERE column_name = 'trade_flow' "
            "ORDER BY table_name",
        )
    )


def _checks(dsn: str) -> list[tuple[object, ...]]:
    return asyncio.run(
        _rows(
            dsn,
            "SELECT conname FROM pg_constraint WHERE conname LIKE '%trade_flow%' ORDER BY 1",
        )
    )


def test_ac1_backfill_and_round_trip(db: tuple[Config, str]) -> None:
    cfg, dsn = db
    command.upgrade(cfg, PARENT)
    asyncio.run(_admin(dsn, *_seed(str(uuid.uuid4()), str(uuid.uuid4()))))
    assert _columns(dsn) == []

    command.upgrade(cfg, "0380")
    for table in TABLES:
        assert asyncio.run(_rows(dsn, f"SELECT trade_flow FROM {table}")) == [("direct",)]
    assert _columns(dsn) == [
        ("purchase_orders", "NO", "'direct'::character varying", 16),
        ("sales_orders", "NO", "'direct'::character varying", 16),
        ("shipments", "NO", "'direct'::character varying", 16),
    ]
    assert _checks(dsn) == [
        ("ck_purchase_orders_trade_flow_valid",),
        ("ck_sales_orders_trade_flow_valid",),
        ("ck_shipments_trade_flow_valid",),
    ]
    # Every flow is allowed; anything else is refused by the database.
    for flow in ("re_export", "transshipment", "merchant", "direct"):
        asyncio.run(_admin(dsn, f"UPDATE shipments SET trade_flow = '{flow}'"))
    for table in TABLES:
        with pytest.raises(IntegrityError):
            asyncio.run(_admin(dsn, f"UPDATE {table} SET trade_flow = 'triangular'"))
    # Forced RLS on the three tables is untouched.
    forced = asyncio.run(
        _rows(
            dsn,
            "SELECT relname, relrowsecurity, relforcerowsecurity FROM pg_class "
            "WHERE relname IN ('sales_orders', 'purchase_orders', 'shipments') ORDER BY 1",
        )
    )
    assert forced == [
        ("purchase_orders", True, True),
        ("sales_orders", True, True),
        ("shipments", True, True),
    ]

    command.downgrade(cfg, PARENT)
    assert _columns(dsn) == []
    assert _checks(dsn) == []
    for table in TABLES:  # rows stay, only the column goes
        assert asyncio.run(_rows(dsn, f"SELECT count(*) FROM {table}")) == [(1,)]

    command.upgrade(cfg, "head")
    for table in TABLES:
        assert asyncio.run(_rows(dsn, f"SELECT trade_flow FROM {table}")) == [("direct",)]

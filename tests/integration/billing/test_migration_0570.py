"""Migration 0570 (ADR 0435) on an empty database: it creates the four billing tables with the
contract's columns, checks, indexes, grants and RLS, seeds the placeholder catalogue, and the
downgrade to its parent drops everything cleanly so the upgrade runs again."""

from __future__ import annotations

import asyncio
import importlib.util
import uuid
from pathlib import Path
from types import ModuleType
from typing import Any

from alembic import command
from alembic.config import Config
from pydantic import SecretStr
from sqlalchemy import text
from sqlalchemy.ext.asyncio import create_async_engine

from tests.integration.test_migrations import empty_db

__all__ = ["empty_db"]

MIGRATION = Path(__file__).resolve().parents[3] / "alembic" / "versions" / "0570_billing.py"
TABLES = {
    "billing_plans",
    "billing_plan_prices",
    "billing_plan_entitlements",
    "workspace_subscriptions",
}

# (column, data type, nullable) per table, as information_schema reports them.
COLUMNS: dict[str, set[tuple[str, str, str]]] = {
    "billing_plans": {
        ("code", "character varying(40)", "NO"),
        ("name", "character varying(120)", "NO"),
        ("description", "text", "YES"),
        ("interval", "character varying(10)", "NO"),
        ("trial_days", "integer", "NO"),
        ("is_public", "boolean", "NO"),
        ("sort_order", "integer", "NO"),
        ("archived_at", "timestamp with time zone", "YES"),
        ("created_at", "timestamp with time zone", "NO"),
        ("updated_at", "timestamp with time zone", "NO"),
    },
    "billing_plan_prices": {
        ("id", "uuid", "NO"),
        ("plan_code", "character varying(40)", "NO"),
        ("currency", "character(3)", "NO"),
        ("amount", "numeric(18,4)", "NO"),
        ("extra_seat_amount", "numeric(18,4)", "NO"),
        ("effective_from", "date", "NO"),
    },
    "billing_plan_entitlements": {
        ("plan_code", "character varying(40)", "NO"),
        ("key", "character varying(60)", "NO"),
        ("int_value", "numeric(18,4)", "YES"),
        ("bool_value", "boolean", "YES"),
    },
    "workspace_subscriptions": {
        ("id", "uuid", "NO"),
        ("tenant_id", "uuid", "NO"),
        ("plan_code", "character varying(40)", "NO"),
        ("currency", "character(3)", "NO"),
        ("status", "character varying(16)", "NO"),
        ("trial_ends_at", "timestamp with time zone", "YES"),
        ("current_period_start", "timestamp with time zone", "YES"),
        ("current_period_end", "timestamp with time zone", "YES"),
        ("cancel_at_period_end", "boolean", "NO"),
        ("cancelled_at", "timestamp with time zone", "YES"),
        ("past_due_since", "timestamp with time zone", "YES"),
        ("extra_seats", "integer", "NO"),
        ("billing_email", "character varying(320)", "YES"),
        ("tax_registration_id", "uuid", "YES"),
        ("provider", "character varying(20)", "NO"),
        ("provider_customer_id", "character varying(255)", "YES"),
        ("provider_subscription_id", "character varying(255)", "YES"),
        ("created_at", "timestamp with time zone", "NO"),
        ("updated_at", "timestamp with time zone", "NO"),
        ("created_by", "uuid", "YES"),
        ("updated_by", "uuid", "YES"),
        ("version", "integer", "NO"),
    },
}

CONSTRAINTS: dict[str, set[str]] = {
    "billing_plans": {
        "pk_billing_plans",
        "ck_billing_plans_code_format",
        "ck_billing_plans_interval_valid",
        "ck_billing_plans_trial_days_not_negative",
    },
    "billing_plan_prices": {
        "pk_billing_plan_prices",
        "fk_billing_plan_prices_plan_code_billing_plans",
        "uq_billing_plan_prices_plan_code",
        "ck_billing_plan_prices_currency_format",
        "ck_billing_plan_prices_amount_not_negative",
        "ck_billing_plan_prices_extra_seat_amount_not_negative",
    },
    "billing_plan_entitlements": {
        "pk_billing_plan_entitlements",
        "fk_billing_plan_entitlements_plan_code_billing_plans",
        "ck_billing_plan_entitlements_key_valid",
        "ck_billing_plan_entitlements_int_value_not_negative",
        "ck_billing_plan_entitlements_value_shape",
    },
    "workspace_subscriptions": {
        "pk_workspace_subscriptions",
        "uq_workspace_subscriptions_tenant_id",
        "fk_workspace_subscriptions_plan_code_billing_plans",
        "fk_workspace_subscriptions_tax_registration_id_company__c93c",
        "ck_workspace_subscriptions_currency_format",
        "ck_workspace_subscriptions_status_valid",
        "ck_workspace_subscriptions_provider_valid",
        "ck_workspace_subscriptions_extra_seats_not_negative",
        "ck_workspace_subscriptions_period_order",
    },
}


def _parent() -> str:
    spec = importlib.util.spec_from_file_location("migration_0570", MIGRATION)
    assert spec is not None
    assert spec.loader is not None
    module: ModuleType = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    assert module.revision == "0570"
    parent = module.down_revision
    assert isinstance(parent, str)
    return parent


async def _run(dsn: str, sql: str, **params: Any) -> list[Any]:
    engine = create_async_engine(dsn)
    try:
        async with engine.begin() as conn:
            await conn.execute(text(f"SET LOCAL app.tenant_id = '{uuid.uuid4()}'"))
            result = await conn.execute(text(sql), params)
            return list(result.all()) if result.returns_rows else []
    finally:
        await engine.dispose()


def run(url: str, sql: str, **params: Any) -> list[Any]:
    return asyncio.run(_run(url, sql, **params))


def _tables(url: str) -> set[str]:
    rows = run(
        url,
        "SELECT relname FROM pg_class WHERE relkind IN ('r', 'p')"
        " AND (relname LIKE 'billing_%' OR relname = 'workspace_subscriptions')",
    )
    return {r[0] for r in rows}


def _columns(url: str, table: str) -> set[tuple[str, str, str]]:
    rows = run(
        url,
        "SELECT a.attname, format_type(a.atttypid, a.atttypmod),"
        " CASE WHEN a.attnotnull THEN 'NO' ELSE 'YES' END"
        " FROM pg_attribute a WHERE a.attrelid = CAST(:t AS regclass)"
        " AND a.attnum > 0 AND NOT a.attisdropped",
        t=table,
    )
    return {(r[0], r[1], r[2]) for r in rows}


def _constraints(url: str, table: str) -> dict[str, str]:
    rows = run(
        url,
        "SELECT conname, pg_get_constraintdef(oid) FROM pg_constraint"
        " WHERE conrelid = CAST(:t AS regclass)",
        t=table,
    )
    return {r[0]: r[1] for r in rows}


def _check_schema(url: str) -> None:
    assert _tables(url) == TABLES
    for table in TABLES:
        assert _columns(url, table) == COLUMNS[table], table
        assert set(_constraints(url, table)) == CONSTRAINTS[table], table

    subs = _constraints(url, "workspace_subscriptions")
    assert (
        "ON DELETE SET NULL" in subs["fk_workspace_subscriptions_tax_registration_id_company__c93c"]
    )
    assert "UNIQUE (tenant_id)" in subs["uq_workspace_subscriptions_tenant_id"]
    for status in ("trialing", "active", "past_due", "cancelled"):
        assert f"'{status}'" in subs["ck_workspace_subscriptions_status_valid"]
    for provider in ("fake", "stripe", "razorpay", "paddle"):
        assert f"'{provider}'" in subs["ck_workspace_subscriptions_provider_valid"]
    prices = _constraints(url, "billing_plan_prices")
    assert (
        "UNIQUE (plan_code, currency, effective_from)" in prices["uq_billing_plan_prices_plan_code"]
    )
    entitlements = _constraints(url, "billing_plan_entitlements")
    assert "PRIMARY KEY (plan_code, key)" in entitlements["pk_billing_plan_entitlements"]

    [(index,)] = run(
        url,
        "SELECT indexdef FROM pg_indexes"
        " WHERE indexname = 'uq_workspace_subscriptions_provider_subscription'",
    )
    assert "UNIQUE INDEX" in index
    assert "(provider, provider_subscription_id)" in index
    assert "WHERE (provider_subscription_id IS NOT NULL)" in index

    # RLS: the tenant table is enabled + forced with the policy; the catalogue has none.
    rls = dict(
        (r[0], (r[1], r[2]))
        for r in run(
            url,
            "SELECT relname, relrowsecurity, relforcerowsecurity FROM pg_class"
            " WHERE relname = ANY(:names)",
            names=sorted(TABLES),
        )
    )
    assert rls["workspace_subscriptions"] == (True, True)
    assert run(
        url,
        "SELECT count(*) FROM pg_policies"
        " WHERE tablename = 'workspace_subscriptions' AND policyname = 'tenant_isolation'",
    ) == [(1,)]
    for table in TABLES - {"workspace_subscriptions"}:
        assert rls[table] == (False, False), table

    # Grants: the app role reads the catalogue and reads/writes only the tenant table.
    for table in TABLES:
        privileges = {
            p
            for p in ("SELECT", "INSERT", "UPDATE", "DELETE")
            if run(url, "SELECT has_table_privilege('eximflow_app', :t, :p)", t=table, p=p)
            == [(True,)]
        }
        expected = (
            {"SELECT", "INSERT", "UPDATE", "DELETE"}
            if table == "workspace_subscriptions"
            else {"SELECT"}
        )
        assert privileges == expected, table

    # The webhook tenant lookup: SECURITY DEFINER, owned by the scheduler role (BYPASSRLS),
    # executable by the app role and not by PUBLIC.
    assert run(
        url,
        "SELECT p.prosecdef, pg_get_userbyid(p.proowner),"
        " has_function_privilege('eximflow_app', p.oid, 'EXECUTE'),"
        " pg_get_function_result(p.oid)"
        " FROM pg_proc p WHERE p.proname = 'tenant_for_provider_subscription'",
    ) == [(True, "eximflow_scheduler", True, "uuid")]


def _lookup_functions(url: str) -> list[Any]:
    return run(url, "SELECT 1 FROM pg_proc WHERE proname = 'tenant_for_provider_subscription'")


def _check_seed(url: str) -> None:
    plans = run(
        url,
        "SELECT code, name, description, interval, trial_days, is_public, sort_order,"
        " archived_at FROM billing_plans WHERE code <> 'early_access' ORDER BY sort_order",
    )
    assert plans == [
        ("starter", "Starter", None, "month", 14, True, 10, None),
        ("growth", "Growth", None, "month", 14, True, 20, None),
        ("scale", "Scale", None, "month", 14, True, 30, None),
    ]
    prices = run(
        url,
        "SELECT plan_code, currency, amount::text, extra_seat_amount::text,"
        " effective_from::text FROM billing_plan_prices WHERE plan_code <> 'early_access'"
        " ORDER BY plan_code, currency",
    )
    assert ("growth", "USD", "499.0000", "25.0000", "2026-12-01") in prices
    assert ("growth", "INR", "41999.0000", "1999.0000", "2026-12-01") in prices
    assert {(p[0], p[1]) for p in prices} == {
        (code, currency) for code in ("starter", "growth", "scale") for currency in ("USD", "INR")
    }
    per_plan = run(
        url,
        "SELECT plan_code, count(*), count(*) FILTER (WHERE key LIKE 'meter:%'),"
        " count(*) FILTER (WHERE key LIKE 'feature:%') FROM billing_plan_entitlements"
        " WHERE plan_code <> 'early_access' GROUP BY plan_code ORDER BY plan_code",
    )
    assert per_plan == [("growth", 10, 9, 0), ("scale", 10, 9, 0), ("starter", 10, 9, 0)]


def test_ac1_migration_round_trip(empty_db: Config) -> None:
    dsn = empty_db.attributes["dsn"]
    assert isinstance(dsn, SecretStr)
    url = dsn.get_secret_value()
    parent = _parent()

    command.upgrade(empty_db, parent)
    assert _tables(url) == set()

    command.upgrade(empty_db, "0570")
    _check_schema(url)
    _check_seed(url)

    command.downgrade(empty_db, parent)
    assert _tables(url) == set()
    assert _lookup_functions(url) == []

    # A clean downgrade leaves nothing that would break the next upgrade.
    command.upgrade(empty_db, "head")
    _check_schema(url)
    _check_seed(url)

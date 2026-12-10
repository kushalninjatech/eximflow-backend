"""Tenant isolation for EVERY table, discovered from the live schema (BUILD_PROMPT §2).

Any table a module adds with a `tenant_id` column is covered automatically: it must have RLS
enabled AND forced, the tenant_isolation policy, and the app role must not own it. Tables without
`tenant_id` must be explicitly listed as global or reference data.
"""

from __future__ import annotations

import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine

from app.db.rls import TENANT_PREDICATE

# Tables that are deliberately not tenant-scoped. Add reference/global tables here on purpose.
GLOBAL_TABLES = {
    "alembic_version",
    "tenants",
    "users",
    "auth_identities",
    "webhook_events",
    # Sign-up screening log (ADR 0120): a refused workspace has no tenant.
    "signup_screenings",
    "user_channels",  # --- #108 owner WhatsApp links, global per user (ADR 0463)
    # --- #168 platform operators and the regulatory-watch base (ADR 0269)
    "platform_operators",
    "ops_audit",
    "reg_sources",
    "reg_snapshots",
    "pack_change_proposals",
    "pack_updates",
    "published_ai_metrics",
    # --- end #168
    "ops_workspace_stats",  # --- #708 platform insights: daily aggregates per workspace (ADR 0703)
    "platform_settings",  # --- #741 credit policy: platform-wide settings from /ops (ADR 0760)
    "ops_workspace_ai_overrides",  # --- #716 platform AI override, one row per workspace (ADR 0706)
}
REFERENCE_PREFIXES = (
    "countries",
    "currencies",
    "ports",
    "incoterms",
    "units",
    "package_types",
    "container_types",
    "imdg_classes",
    "hs_",
    "tariff_",
    # Product registries, app role read-only (ADR 0031)
    "document_types",
    "canonical_fields",
    # Official sanctions lists, maintained by the list ingestion job (ADR 0234)
    "screening_list_",
    # --- #181 billing model: the plan catalogue, app role read-only (ADR 0435)
    "billing_plan",
    # --- #706 AI credits: the rate card, app role read-only (ADR 0702)
    "ai_credit_rates",
)


async def _tables(engine: AsyncEngine) -> dict[str, dict[str, object]]:
    sql = text(
        """
        SELECT c.relname, c.relrowsecurity, c.relforcerowsecurity,
               pg_get_userbyid(c.relowner) AS owner,
               EXISTS (SELECT 1 FROM information_schema.columns col
                       WHERE col.table_schema = 'public' AND col.table_name = c.relname
                         AND col.column_name = 'tenant_id') AS has_tenant,
               (SELECT string_agg(qual, ' ') FROM pg_policies p
                 WHERE p.tablename = c.relname AND p.policyname = 'tenant_isolation') AS qual,
               c.relispartition
        FROM pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace
        WHERE n.nspname = 'public' AND c.relkind IN ('r', 'p')
        """
    )
    async with engine.connect() as conn:
        rows = (await conn.execute(sql)).mappings().all()
    return {r["relname"]: dict(r) for r in rows}


async def test_every_tenant_table_has_forced_rls_and_the_policy(owner_engine: AsyncEngine) -> None:
    tables = await _tables(owner_engine)
    tenant_tables = {
        name: t for name, t in tables.items() if t["has_tenant"] and not t["relispartition"]
    }
    assert len(tenant_tables) >= 12
    problems = []
    for name, t in sorted(tenant_tables.items()):
        if not (t["relrowsecurity"] and t["relforcerowsecurity"]):
            problems.append(f"{name}: RLS not enabled+forced")
        if not t["qual"] or "app.tenant_id" not in str(t["qual"]):
            problems.append(f"{name}: missing tenant_isolation policy")
    assert problems == []
    assert "NULLIF" in TENANT_PREDICATE


async def test_no_table_is_owned_by_the_app_role(owner_engine: AsyncEngine) -> None:
    tables = await _tables(owner_engine)
    assert [n for n, t in tables.items() if t["owner"] == "eximflow_app"] == []


async def test_tables_without_tenant_id_are_declared_global(owner_engine: AsyncEngine) -> None:
    tables = await _tables(owner_engine)
    undeclared = [
        name
        for name, t in tables.items()
        if not t["has_tenant"]
        and not t["relispartition"]
        and name not in GLOBAL_TABLES
        and not name.startswith(REFERENCE_PREFIXES)
        and name != "rls_probe"
    ]
    assert undeclared == [], "Add tenant_id + RLS, or declare the table global on purpose"


@pytest.mark.parametrize("table", ["parties", "products", "outbox", "audit_log", "memberships"])
async def test_app_role_sees_nothing_without_a_tenant(app_engine: AsyncEngine, table: str) -> None:
    async with app_engine.connect() as conn:
        assert (await conn.execute(text(f"SELECT count(*) FROM {table}"))).scalar_one() == 0

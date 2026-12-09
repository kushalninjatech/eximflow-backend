"""The seven platform tables are global and narrow (#168 AC5): no RLS, the app role has no DELETE
on any, and no UPDATE on the append-only ones; they're declared global on purpose."""

from __future__ import annotations

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine

from tests.integration.test_rls_all_tables import GLOBAL_TABLES

MAINTAINED = {"platform_operators", "reg_sources", "pack_change_proposals", "published_ai_metrics"}
APPEND_ONLY = {"ops_audit", "reg_snapshots", "pack_updates"}
TABLES = MAINTAINED | APPEND_ONLY


async def test_ac5_app_role_grants(owner_engine: AsyncEngine, app_engine: AsyncEngine) -> None:
    async with owner_engine.connect() as conn:
        rows = (
            await conn.execute(
                text(
                    "SELECT table_name, privilege_type FROM information_schema.role_table_grants "
                    "WHERE grantee = 'eximflow_app' AND table_schema = 'public' "
                    "AND table_name = ANY(:t)"
                ),
                {"t": sorted(TABLES)},
            )
        ).all()
        owners = (
            await conn.execute(
                text(
                    "SELECT relname, pg_get_userbyid(relowner), relrowsecurity FROM pg_class "
                    "WHERE relname = ANY(:t) AND relkind = 'r'"
                ),
                {"t": sorted(TABLES)},
            )
        ).all()
    grants: dict[str, set[str]] = {}
    for table, privilege in rows:
        grants.setdefault(table, set()).add(privilege)
    assert {t: grants.get(t, set()) for t in MAINTAINED} == {
        t: {"SELECT", "INSERT", "UPDATE"} for t in MAINTAINED
    }
    assert {t: grants.get(t, set()) for t in APPEND_ONLY} == {
        t: {"SELECT", "INSERT"} for t in APPEND_ONLY
    }
    assert {name for name, owner, _ in owners} == TABLES
    assert all(owner != "eximflow_app" for _, owner, _ in owners)
    assert all(not rls for _, _, rls in owners)  # global: no tenant_id, no RLS
    assert TABLES <= GLOBAL_TABLES

    # The app role really can't delete from any, nor rewrite the append-only ones.
    async with app_engine.connect() as conn:
        for table in sorted(TABLES):
            has_delete = (
                await conn.execute(
                    text("SELECT has_table_privilege(current_user, :t, 'DELETE')"), {"t": table}
                )
            ).scalar_one()
            assert has_delete is False, table
        for table in sorted(APPEND_ONLY):
            has_update = (
                await conn.execute(
                    text("SELECT has_table_privilege(current_user, :t, 'UPDATE')"), {"t": table}
                )
            ).scalar_one()
            assert has_update is False, table

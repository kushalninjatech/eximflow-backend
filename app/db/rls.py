"""SQL for tenant row-level security. Migrations call `tenant_rls_sql` for every tenant table."""

from __future__ import annotations

import re

APP_ROLE = "eximflow_app"
OWNER_ROLE = "eximflow_owner"
# NOLOGIN, BYPASSRLS. Owns only the SECURITY DEFINER functions that tell the scheduler which
# tenants have due work; they return tenant ids, never row contents.
SCHEDULER_ROLE = "eximflow_scheduler"
# NOLOGIN. Writes the global sanctions-list tables (ADR 0234 §2). The app role is a member WITH
# INHERIT FALSE, SET TRUE: it gets these privileges only after `SET LOCAL ROLE`, which only the
# list ingestion transaction does.
SCREENING_LISTS_ROLE = "eximflow_screening_lists"

# NULLIF: after a SET LOCAL ends, current_setting returns '' rather than NULL,
# and ''::uuid would raise instead of matching nothing.
TENANT_PREDICATE = "tenant_id = NULLIF(current_setting('app.tenant_id', true), '')::uuid"

_IDENT = re.compile(r"^[a-z_][a-z0-9_]*$")


def _ident(name: str) -> str:
    if not _IDENT.fullmatch(name):
        raise ValueError(f"unsafe identifier: {name!r}")
    return name


def tenant_rls_sql(table: str) -> list[str]:
    t = _ident(table)
    return [
        f"ALTER TABLE {t} ENABLE ROW LEVEL SECURITY",
        f"ALTER TABLE {t} FORCE ROW LEVEL SECURITY",
        f"CREATE POLICY tenant_isolation ON {t} "
        f"USING ({TENANT_PREDICATE}) WITH CHECK ({TENANT_PREDICATE})",
        f"GRANT SELECT, INSERT, UPDATE, DELETE ON {t} TO {APP_ROLE}",
    ]


def reference_table_sql(table: str) -> list[str]:
    """Global (non-tenant) reference data: readable by the app, written by migrations/seed."""
    t = _ident(table)
    return [f"GRANT SELECT ON {t} TO {APP_ROLE}"]


def global_table_sql(table: str) -> list[str]:
    """Global (non-tenant) tables the app maintains itself: tenants, users, auth identities.

    No RLS: these are how a request finds its tenant. Services expose them only through
    tenant-checked code paths.
    """
    t = _ident(table)
    return [f"GRANT SELECT, INSERT, UPDATE ON {t} TO {APP_ROLE}"]


def scheduler_functions_sql() -> list[str]:
    """Functions beat calls to find tenants with due timers / dispatchable outbox items."""
    return [
        f"GRANT SELECT ON timers, outbox TO {SCHEDULER_ROLE}",
        """
        CREATE FUNCTION due_timer_tenants(at timestamptz, max_tenants int)
        RETURNS SETOF uuid LANGUAGE sql STABLE SECURITY DEFINER
        SET search_path = public, pg_temp AS $$
            SELECT DISTINCT tenant_id FROM timers
            WHERE status = 'pending' AND due_at <= at
            LIMIT max_tenants
        $$
        """,
        """
        CREATE FUNCTION due_outbox_tenants(at timestamptz, max_tenants int)
        RETURNS SETOF uuid LANGUAGE sql STABLE SECURITY DEFINER
        SET search_path = public, pg_temp AS $$
            SELECT DISTINCT tenant_id FROM outbox
            WHERE status = 'pending' AND next_attempt_at <= at
              AND (not_before IS NULL OR not_before <= at)
            LIMIT max_tenants
        $$
        """,
        # A function's owner needs CREATE on its schema at the moment ownership moves; it is
        # revoked right after, so the scheduler role can own these two and create nothing else.
        f"GRANT CREATE ON SCHEMA public TO {SCHEDULER_ROLE}",
        f"ALTER FUNCTION due_timer_tenants(timestamptz, int) OWNER TO {SCHEDULER_ROLE}",
        f"ALTER FUNCTION due_outbox_tenants(timestamptz, int) OWNER TO {SCHEDULER_ROLE}",
        f"REVOKE CREATE ON SCHEMA public FROM {SCHEDULER_ROLE}",
        "REVOKE ALL ON FUNCTION due_timer_tenants(timestamptz, int) FROM PUBLIC",
        "REVOKE ALL ON FUNCTION due_outbox_tenants(timestamptz, int) FROM PUBLIC",
        f"GRANT EXECUTE ON FUNCTION due_timer_tenants(timestamptz, int) TO {APP_ROLE}",
        f"GRANT EXECUTE ON FUNCTION due_outbox_tenants(timestamptz, int) TO {APP_ROLE}",
    ]


def partitioned_default_sql(table: str) -> list[str]:
    """A DEFAULT partition so inserts never fail; monthly partitions are added by maintenance."""
    t = _ident(table)
    return [f"CREATE TABLE {t}_default PARTITION OF {t} DEFAULT"]

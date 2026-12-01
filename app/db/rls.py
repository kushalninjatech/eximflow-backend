"""SQL for tenant row-level security. Migrations call `tenant_rls_sql` for every tenant table."""

from __future__ import annotations

import re

APP_ROLE = "eximflow_app"
OWNER_ROLE = "eximflow_owner"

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

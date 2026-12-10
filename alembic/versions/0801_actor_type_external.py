"""actor type `external`: outside people act through the portal (ADR 0410 §5, #182)

Revision ID: 0801
Revises: 0794
Create Date: 2026-12-10

Written by hand.

- The four `actor_type` CHECKs (`audit_log` and `domain_events`, both partitioned: the constraint
  is redefined on the parent and reaches every partition; `milestone_revisions`;
  `shipment_track_changes`) are rebuilt from their live definitions with `external` added, so an
  audit row or event written during a portal request says an outside person acted.
- Two SECURITY DEFINER lookups for the portal sign-in resolver, owned by the scheduler role (it
  bypasses RLS) and granted to the app role like `tenant_for_share_link` (0492). Each returns only
  `(tenant_id, external_user_id)` pairs, never other columns:
  `portal_links_for_subject(text)`: every row (archived or not) linked to a Clerk user;
  `portal_invitations_for_email(text)`: live, not-yet-linked rows invited at an address.
  The scheduler role may read only the columns they filter on.

The downgrade refuses while any row says `external` (it would fail the narrower CHECK), then drops
the functions and the column grant and rebuilds the CHECKs without `external`.
"""

from __future__ import annotations

import re
from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

from app.db.rls import APP_ROLE, SCHEDULER_ROLE

revision: str = "0801"
down_revision: str | None = "0794"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

TABLES = ("audit_log", "domain_events", "milestone_revisions", "shipment_track_changes")
EXTERNAL = "external"
LOOKUP_COLUMNS = "id, tenant_id, email, auth_subject, archived_at"

FUNCTIONS = (
    (
        "portal_links_for_subject",
        "text",
        """
CREATE FUNCTION portal_links_for_subject(p_subject text)
RETURNS TABLE (tenant_id uuid, external_user_id uuid) LANGUAGE sql STABLE SECURITY DEFINER
SET search_path = public, pg_temp AS $$
    SELECT e.tenant_id, e.id FROM external_users e
    WHERE e.auth_subject = p_subject
    ORDER BY e.tenant_id
$$
""",
    ),
    (
        "portal_invitations_for_email",
        "text",
        """
CREATE FUNCTION portal_invitations_for_email(p_email text)
RETURNS TABLE (tenant_id uuid, external_user_id uuid) LANGUAGE sql STABLE SECURITY DEFINER
SET search_path = public, pg_temp AS $$
    SELECT e.tenant_id, e.id FROM external_users e
    WHERE lower(e.email) = lower(trim(p_email))
      AND e.auth_subject IS NULL AND e.archived_at IS NULL
    ORDER BY e.tenant_id
$$
""",
    ),
)


def _name(table: str) -> str:
    return f"ck_{table}_actor_type_valid"


def _actor_types(table: str) -> list[str]:
    """The values the table's actor_type CHECK allows today, read from the catalog."""
    definition = (
        op.get_bind()
        .execute(
            sa.text(
                "SELECT pg_get_constraintdef(c.oid) FROM pg_constraint c"
                " WHERE c.conrelid = CAST(:table AS regclass) AND c.conname = :name"
            ),
            {"table": table, "name": _name(table)},
        )
        .scalar_one()
    )
    return list(dict.fromkeys(re.findall(r"'([a-z_]+)'", str(definition))))


def _set_actor_types(table: str, values: Sequence[str]) -> None:
    listed = ", ".join(f"'{v}'" for v in values)
    op.execute(f"ALTER TABLE {table} DROP CONSTRAINT {_name(table)}")
    op.execute(
        f"ALTER TABLE {table} ADD CONSTRAINT {_name(table)} CHECK (actor_type IN ({listed}))"
    )


def _external_rows(table: str) -> int:
    """Rows of every tenant that say `external`: FORCE RLS hides them even from the owner, so it
    is lifted for the count, inside the migration's transaction."""
    bind = op.get_bind()
    forced = bool(
        bind.execute(
            sa.text("SELECT relforcerowsecurity FROM pg_class WHERE oid = CAST(:t AS regclass)"),
            {"t": table},
        ).scalar_one()
    )
    if forced:
        op.execute(f"ALTER TABLE {table} NO FORCE ROW LEVEL SECURITY")
    count = int(
        bind.execute(
            sa.text(f"SELECT count(*) FROM {table} WHERE actor_type = :a"), {"a": EXTERNAL}
        ).scalar_one()
    )
    if forced:
        op.execute(f"ALTER TABLE {table} FORCE ROW LEVEL SECURITY")
    return count


def upgrade() -> None:
    for table in TABLES:
        values = _actor_types(table)
        if EXTERNAL not in values:
            _set_actor_types(table, [*values, EXTERNAL])

    op.execute(f"GRANT SELECT ({LOOKUP_COLUMNS}) ON external_users TO {SCHEDULER_ROLE}")
    # The scheduler role owns the functions (it bypasses RLS) and may create nothing else.
    op.execute(f"GRANT CREATE ON SCHEMA public TO {SCHEDULER_ROLE}")
    for name, args, body in FUNCTIONS:
        op.execute(body)
        op.execute(f"ALTER FUNCTION {name}({args}) OWNER TO {SCHEDULER_ROLE}")
        op.execute(f"REVOKE ALL ON FUNCTION {name}({args}) FROM PUBLIC")
        op.execute(f"GRANT EXECUTE ON FUNCTION {name}({args}) TO {APP_ROLE}")
    op.execute(f"REVOKE CREATE ON SCHEMA public FROM {SCHEDULER_ROLE}")


def downgrade() -> None:
    used = {table: n for table in TABLES if (n := _external_rows(table))}
    if used:
        raise RuntimeError(
            "Can't downgrade 0801: rows still record an outside person as the actor "
            f"({', '.join(f'{t}: {n}' for t, n in used.items())})."
        )
    for name, args, _ in FUNCTIONS:
        op.execute(f"DROP FUNCTION IF EXISTS {name}({args})")
    op.execute(f"REVOKE SELECT ({LOOKUP_COLUMNS}) ON external_users FROM {SCHEDULER_ROLE}")
    for table in TABLES:
        values = _actor_types(table)
        if EXTERNAL in values:
            _set_actor_types(table, [v for v in values if v != EXTERNAL])

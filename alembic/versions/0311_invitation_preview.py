"""invitation preview: the tenant of an invitation, for the public accept-invitation page

Revision ID: 0311
Revises: 0560
Create Date: 2026-12-06

Written by hand (#61, ACC-03).

- `invitation_tenant(uuid)`: a SECURITY DEFINER function owned by the scheduler role (it bypasses
  RLS), exactly like `tenant_for_share_link` (migration 0492) and `tenant_for_api_key` (0075). It
  returns the tenant id of the invitation with that id whatever its state, NULL for an unknown id,
  and nothing else. The public preview then reads the invitation inside that tenant's own RLS
  transaction.
- The scheduler role may read `invitations` (the function runs as it).

The ticket reserved `down_revision = "0075"`; the branch's head when it was written was 0560, so
it chains there (one head; the orchestrator re-chains at merge).
"""

from __future__ import annotations

from collections.abc import Sequence

from alembic import op

from app.db.rls import APP_ROLE, SCHEDULER_ROLE

revision: str = "0311"
down_revision: str | None = "0560"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

TABLE = "invitations"

LOOKUP = """
CREATE FUNCTION invitation_tenant(p_invitation_id uuid)
RETURNS uuid LANGUAGE sql STABLE SECURITY DEFINER
SET search_path = public, pg_temp AS $$
    SELECT tenant_id FROM invitations WHERE id = p_invitation_id LIMIT 1
$$
"""
FUNCTION = ("invitation_tenant", "uuid")


def upgrade() -> None:
    name, args = FUNCTION
    op.execute(LOOKUP)
    op.execute(f"GRANT SELECT ON {TABLE} TO {SCHEDULER_ROLE}")
    # The scheduler role owns the function (it bypasses RLS) and may create nothing else.
    op.execute(f"GRANT CREATE ON SCHEMA public TO {SCHEDULER_ROLE}")
    op.execute(f"ALTER FUNCTION {name}({args}) OWNER TO {SCHEDULER_ROLE}")
    op.execute(f"REVOKE CREATE ON SCHEMA public FROM {SCHEDULER_ROLE}")
    op.execute(f"REVOKE ALL ON FUNCTION {name}({args}) FROM PUBLIC")
    op.execute(f"GRANT EXECUTE ON FUNCTION {name}({args}) TO {APP_ROLE}")


def downgrade() -> None:
    name, args = FUNCTION
    op.execute(f"DROP FUNCTION IF EXISTS {name}({args})")
    op.execute(f"REVOKE ALL ON {TABLE} FROM {SCHEDULER_ROLE}")

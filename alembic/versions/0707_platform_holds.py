"""platform holds: EximFlow can put a workspace on hold (ADR 0704)

Revision ID: 0707
Revises: 0720
Create Date: 2026-12-09

Written by hand (ticket #714).

`tenants` gains `platform_hold` (null = no hold; `pending_approval`, `suspended` or `declined`),
`platform_hold_reason` (internal, never shown to members) and `platform_hold_at`, plus a partial
index over the held rows. A separate column, not `tenants.status`: `status = suspended` already
means a workspace claim whose sign-in organisation isn't created yet (ADR 0457).

The scheduler's due-work lookups (`due_timer_tenants`, `due_outbox_tenants`, as 0057 left them)
skip held workspaces, so a held tenant never takes a scan slot from a working one. Data-rights
timers (`workspace.purge`, `workspace.retention_purge`, `workspace.export_expire`) still count
for a held tenant, mirroring the claim rule in `TimerRepository.claim_due`. The scheduler role,
which owns those SECURITY DEFINER functions, may read `tenants (id, platform_hold)` only.

Downgrade restores 0057's function definitions exactly, revokes the column grant, then drops the
index, the CHECK and the three columns.
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0707"
down_revision: str | None = "0720"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

HOLDS = ("pending_approval", "suspended", "declined")
SCHEDULER_ROLE = "eximflow_scheduler"
# `DataRightsTimer` values when this migration was written: they fire while a workspace is held.
DATA_RIGHTS_TIMERS = ("workspace.purge", "workspace.retention_purge", "workspace.export_expire")
_EXEMPT = ", ".join(f"'{k}'" for k in DATA_RIGHTS_TIMERS)

HELD_AWARE = (
    f"""
CREATE OR REPLACE FUNCTION due_timer_tenants(at timestamptz, max_tenants int)
RETURNS SETOF uuid LANGUAGE sql STABLE SECURITY DEFINER
SET search_path = public, pg_temp AS $$
    SELECT tm.tenant_id FROM timers tm
    WHERE tm.status = 'pending' AND tm.due_at <= at
      AND (
        tm.kind IN ({_EXEMPT})
        OR NOT EXISTS (
            SELECT 1 FROM tenants t WHERE t.id = tm.tenant_id AND t.platform_hold IS NOT NULL
        )
      )
    GROUP BY tm.tenant_id
    ORDER BY min(tm.due_at), tm.tenant_id
    LIMIT max_tenants
$$
""",
    """
CREATE OR REPLACE FUNCTION due_outbox_tenants(at timestamptz, max_tenants int)
RETURNS SETOF uuid LANGUAGE sql STABLE SECURITY DEFINER
SET search_path = public, pg_temp AS $$
    SELECT o.tenant_id FROM outbox o
    WHERE (
        (
            o.status = 'pending' AND o.next_attempt_at <= at
            AND (o.not_before IS NULL OR o.not_before <= at)
        ) OR (o.status = 'dispatching' AND o.next_attempt_at <= at)
      )
      AND NOT EXISTS (
        SELECT 1 FROM tenants t WHERE t.id = o.tenant_id AND t.platform_hold IS NOT NULL
      )
    GROUP BY o.tenant_id
    ORDER BY min(o.next_attempt_at), o.tenant_id
    LIMIT max_tenants
$$
""",
)

# Exactly as 0057 left them.
PREVIOUS = (
    """
CREATE OR REPLACE FUNCTION due_timer_tenants(at timestamptz, max_tenants int)
RETURNS SETOF uuid LANGUAGE sql STABLE SECURITY DEFINER
SET search_path = public, pg_temp AS $$
    SELECT tenant_id FROM timers
    WHERE status = 'pending' AND due_at <= at
    GROUP BY tenant_id
    ORDER BY min(due_at), tenant_id
    LIMIT max_tenants
$$
""",
    """
CREATE OR REPLACE FUNCTION due_outbox_tenants(at timestamptz, max_tenants int)
RETURNS SETOF uuid LANGUAGE sql STABLE SECURITY DEFINER
SET search_path = public, pg_temp AS $$
    SELECT tenant_id FROM outbox
    WHERE (
        status = 'pending' AND next_attempt_at <= at
        AND (not_before IS NULL OR not_before <= at)
    ) OR (status = 'dispatching' AND next_attempt_at <= at)
    GROUP BY tenant_id
    ORDER BY min(next_attempt_at), tenant_id
    LIMIT max_tenants
$$
""",
)


def upgrade() -> None:
    op.add_column("tenants", sa.Column("platform_hold", sa.String(length=20), nullable=True))
    op.add_column(
        "tenants", sa.Column("platform_hold_reason", sa.String(length=500), nullable=True)
    )
    op.add_column(
        "tenants", sa.Column("platform_hold_at", sa.DateTime(timezone=True), nullable=True)
    )
    values = ", ".join(f"'{v}'" for v in HOLDS)
    op.create_check_constraint(
        op.f("ck_tenants_platform_hold_valid"),
        "tenants",
        f"platform_hold IS NULL OR platform_hold IN ({values})",
    )
    op.create_index(
        "ix_tenants_platform_hold",
        "tenants",
        ["platform_hold"],
        postgresql_where=sa.text("platform_hold IS NOT NULL"),
    )
    # The lookups run as the scheduler role: it may read which tenants are held, nothing else.
    op.execute(f"GRANT SELECT (id, platform_hold) ON tenants TO {SCHEDULER_ROLE}")
    for sql in HELD_AWARE:
        op.execute(sql)


def downgrade() -> None:
    for sql in PREVIOUS:
        op.execute(sql)
    op.execute(f"REVOKE SELECT (id, platform_hold) ON tenants FROM {SCHEDULER_ROLE}")
    op.drop_index("ix_tenants_platform_hold", table_name="tenants")
    op.drop_constraint(op.f("ck_tenants_platform_hold_valid"), "tenants", type_="check")
    op.drop_column("tenants", "platform_hold_at")
    op.drop_column("tenants", "platform_hold_reason")
    op.drop_column("tenants", "platform_hold")

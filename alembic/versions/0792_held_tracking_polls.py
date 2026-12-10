"""held tracking polls: the poll scan skips held workspaces (ADR 0761)

Revision ID: 0792
Revises: 0705
Create Date: 2026-12-10

Written by hand (ticket #730).

`due_tracking_poll_tenants` (as 0057 left it) skips a workspace that is on hold (ADR 0704), so a
held tenant's carriers aren't polled and it never takes a scan slot from a working one; its
subscriptions keep their past-due `next_poll_at`, so polling resumes on the first scan after
release. Mirrors 0707 for `due_timer_tenants` / `due_outbox_tenants`; the scheduler role already
reads `tenants (id, platform_hold)` (0707), so grants are unchanged.

Downgrade restores 0057's definition exactly.
"""

from __future__ import annotations

from collections.abc import Sequence

from alembic import op

revision: str = "0792"
down_revision: str | None = "0705"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

HELD_AWARE = """
CREATE OR REPLACE FUNCTION due_tracking_poll_tenants(at timestamptz, max_tenants int)
RETURNS SETOF uuid LANGUAGE sql STABLE SECURITY DEFINER
SET search_path = public, pg_temp AS $$
    SELECT ts.tenant_id FROM tracking_subscriptions ts
    WHERE ts.status IN ('pending', 'awaiting', 'active', 'stopping') AND ts.next_poll_at <= at
      AND NOT EXISTS (
        SELECT 1 FROM tenants t WHERE t.id = ts.tenant_id AND t.platform_hold IS NOT NULL
      )
    GROUP BY ts.tenant_id
    ORDER BY min(ts.next_poll_at), ts.tenant_id
    LIMIT max_tenants
$$
"""

# Exactly as 0057 left it.
PREVIOUS = """
CREATE OR REPLACE FUNCTION due_tracking_poll_tenants(at timestamptz, max_tenants int)
RETURNS SETOF uuid LANGUAGE sql STABLE SECURITY DEFINER
SET search_path = public, pg_temp AS $$
    SELECT tenant_id FROM tracking_subscriptions
    WHERE status IN ('pending', 'awaiting', 'active', 'stopping') AND next_poll_at <= at
    GROUP BY tenant_id
    ORDER BY min(next_poll_at), tenant_id
    LIMIT max_tenants
$$
"""


def upgrade() -> None:
    op.execute(HELD_AWARE)


def downgrade() -> None:
    op.execute(PREVIOUS)

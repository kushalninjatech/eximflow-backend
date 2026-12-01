"""The scheduler's due-work lookups serve the most overdue tenants first.

Revision ID: 0057
Revises: 0052
Create Date: 2026-12-01

`due_timer_tenants`, `due_outbox_tenants` and `due_tracking_poll_tenants` returned up to
`max_tenants` tenants with `SELECT DISTINCT … LIMIT n` and no order. Once more tenants than the cap
have due work, the same tenant could be left out of scan after scan, so its timers (cut-off
reminders, follow-ups), sends and polls would starve. Each function now groups by tenant and orders
by the tenant's oldest due item: a tenant that is passed over keeps its place, and the tenants that
were served move back once their work runs. The functions stay owned by the scheduler role (the
owner role replaces them as a member, as 0012 does); grants are unchanged.

Downgrade restores the previous definitions exactly.
"""

from __future__ import annotations

from collections.abc import Sequence

from alembic import op

revision: str = "0057"
down_revision: str | None = "0052"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

FAIR = (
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
    """
CREATE OR REPLACE FUNCTION due_tracking_poll_tenants(at timestamptz, max_tenants int)
RETURNS SETOF uuid LANGUAGE sql STABLE SECURITY DEFINER
SET search_path = public, pg_temp AS $$
    SELECT tenant_id FROM tracking_subscriptions
    WHERE status IN ('pending', 'awaiting', 'active', 'stopping') AND next_poll_at <= at
    GROUP BY tenant_id
    ORDER BY min(next_poll_at), tenant_id
    LIMIT max_tenants
$$
""",
)

# As created by app.db.rls (0003), 0012 and 0025.
PREVIOUS = (
    """
CREATE OR REPLACE FUNCTION due_timer_tenants(at timestamptz, max_tenants int)
RETURNS SETOF uuid LANGUAGE sql STABLE SECURITY DEFINER
SET search_path = public, pg_temp AS $$
    SELECT DISTINCT tenant_id FROM timers
    WHERE status = 'pending' AND due_at <= at
    LIMIT max_tenants
$$
""",
    """
CREATE OR REPLACE FUNCTION due_outbox_tenants(at timestamptz, max_tenants int)
RETURNS SETOF uuid LANGUAGE sql STABLE SECURITY DEFINER
SET search_path = public, pg_temp AS $$
    SELECT DISTINCT tenant_id FROM outbox
    WHERE (
        status = 'pending' AND next_attempt_at <= at
        AND (not_before IS NULL OR not_before <= at)
    ) OR (status = 'dispatching' AND next_attempt_at <= at)
    LIMIT max_tenants
$$
""",
    """
CREATE OR REPLACE FUNCTION due_tracking_poll_tenants(at timestamptz, max_tenants int)
RETURNS SETOF uuid LANGUAGE sql STABLE SECURITY DEFINER
SET search_path = public, pg_temp AS $$
    SELECT DISTINCT tenant_id FROM tracking_subscriptions
    WHERE status IN ('pending', 'awaiting', 'active', 'stopping') AND next_poll_at <= at
    LIMIT max_tenants
$$
""",
)


def upgrade() -> None:
    for sql in FAIR:
        op.execute(sql)


def downgrade() -> None:
    for sql in PREVIOUS:
        op.execute(sql)

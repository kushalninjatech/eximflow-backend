"""autonomy demotion contracts: notification kinds and route reasons

Revision ID: 0592
Revises: 0535
Create Date: 2026-12-07

Written by hand (ticket #30, ADR 0459).

- `notifications.kind` gains `automation_demoted` (a policy was lowered to "always ask" on its
  own) and `autonomy_digest` (the digest ticket).
- `approvals.route_reason` gains `policy_daily_cap`, `workspace_daily_cap` and `anomaly_hold`
  (the caps ticket). The values land now so the model and the database agree.

No table, no column. CHECKs are read from the catalog and extended, so this composes with other
migrations that add values in either order; the downgrade removes only what this adds (rows that
use them are deleted or mapped to `conditions_not_met`). `down_revision` is the branch head when it
was written; the orchestrator re-chains at merge.
"""

from __future__ import annotations

import re
from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0592"
down_revision: str | None = "0535"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

NOTIFICATION_KINDS = ("automation_demoted", "autonomy_digest")
ROUTE_REASONS = ("policy_daily_cap", "workspace_daily_cap", "anomaly_hold")
FALLBACK_ROUTE_REASON = "conditions_not_met"


def _name(table: str, column: str) -> str:
    return f"ck_{table}_{column}_valid"


def _live_values(table: str, column: str) -> list[str]:
    """The values the column's CHECK allows today (whatever migrations ran before)."""
    definition = (
        op.get_bind()
        .execute(
            sa.text(
                "SELECT pg_get_constraintdef(oid) FROM pg_constraint "
                "WHERE conname = :name AND conrelid = CAST(:table AS regclass)"
            ),
            {"name": _name(table, column), "table": table},
        )
        .scalar_one()
    )
    return list(dict.fromkeys(re.findall(r"'([^']+)'", str(definition))))


def _set(table: str, column: str, values: Sequence[str]) -> None:
    allowed = ", ".join(f"'{v}'" for v in values)
    op.execute(f"ALTER TABLE {table} DROP CONSTRAINT IF EXISTS {_name(table, column)}")
    op.execute(
        f"ALTER TABLE {table} ADD CONSTRAINT {_name(table, column)} CHECK ({column} IN ({allowed}))"
    )


def _extend(table: str, column: str, *added: str) -> None:
    current = _live_values(table, column)
    _set(table, column, [*current, *(v for v in added if v not in current)])


def _shrink(table: str, column: str, *removed: str) -> None:
    _set(table, column, [v for v in _live_values(table, column) if v not in removed])


def _unforced(table: str, *statements: str) -> None:
    """Statements over every tenant's rows: FORCE RLS hides them even from the owner, so it is
    lifted for these statements, inside the migration's transaction."""
    op.execute(f"ALTER TABLE {table} NO FORCE ROW LEVEL SECURITY")
    for statement in statements:
        op.execute(statement)
    op.execute(f"ALTER TABLE {table} FORCE ROW LEVEL SECURITY")


def _in(values: Sequence[str]) -> str:
    return ", ".join(f"'{v}'" for v in values)


def upgrade() -> None:
    _extend("notifications", "kind", *NOTIFICATION_KINDS)
    _extend("approvals", "route_reason", *ROUTE_REASONS)


def downgrade() -> None:
    _unforced(
        "notifications", f"DELETE FROM notifications WHERE kind IN ({_in(NOTIFICATION_KINDS)})"
    )
    _shrink("notifications", "kind", *NOTIFICATION_KINDS)
    _unforced(
        "approvals",
        f"UPDATE approvals SET route_reason = '{FALLBACK_ROUTE_REASON}'"
        f" WHERE route_reason IN ({_in(ROUTE_REASONS)})",
    )
    _shrink("approvals", "route_reason", *ROUTE_REASONS)

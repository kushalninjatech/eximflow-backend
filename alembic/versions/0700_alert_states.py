"""alert states: what a person did to an alert (snooze, assign); notifications gain alert_assigned

Revision ID: 0700
Revises: 0701
Create Date: 2026-12-09

Written by hand (ticket #651, ADR 0700).

- New tenant table `alert_states` (forced RLS): one row per alert key a person snoozed or
  assigned. Alerts themselves are computed on read from existing records, never stored. The row
  stays when the alert is no longer produced (harmless, no cleanup job). The `kind` CHECK lists
  every kind of the feed, including the ones whose sources land in later tickets.
- `notifications.kind` gains `alert_assigned`: the CHECK is read from the catalog and extended,
  so it composes with other migrations that add kinds in either order (#653 does the same).

The revision id 0700 was reserved by the ticket; the chain is by `down_revision`, so it sits on
top of 0701 although it sorts below it.

Downgrade deletes `alert_assigned` notifications, shrinks the CHECK and drops the table.
"""

from __future__ import annotations

import re
from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

from app.db.rls import tenant_rls_sql

revision: str = "0700"
down_revision: str | None = "0701"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

TABLE = "alert_states"
NOTIFICATION_KIND = "alert_assigned"
KINDS = (
    "proceeds_deadline_passed",
    "proceeds_deadline_near",
    "lot_expiring_unallocated",
    "registration_expiring",
    "ebrc_missing",
    "lc_shipment_date_near",
    "lc_presentation_closing",
    "lc_amendment_pending",
    "forward_cover_maturing",
    "incentive_not_credited",
    "quotation_below_margin_floor",
    "documents_incomplete",
    "scrip_expiring",
    "incentive_unclaimed",
)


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


def upgrade() -> None:
    allowed = ", ".join(f"'{k}'" for k in KINDS)
    op.create_table(
        TABLE,
        sa.Column("alert_key", sa.String(length=130), nullable=False),
        sa.Column("kind", sa.String(length=40), nullable=False),
        sa.Column("subject_type", sa.String(length=40), nullable=False),
        sa.Column("subject_id", sa.Uuid(), nullable=False),
        sa.Column("snoozed_until", sa.DateTime(timezone=True), nullable=True),
        sa.Column("assignee_user_id", sa.Uuid(), nullable=True),
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("tenant_id", sa.Uuid(), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column("created_by", sa.Uuid(), nullable=True),
        sa.Column("updated_by", sa.Uuid(), nullable=True),
        sa.Column("version", sa.Integer(), nullable=False),
        sa.CheckConstraint(f"kind IN ({allowed})", name=op.f("ck_alert_states_kind_valid")),
        sa.ForeignKeyConstraint(
            ["assignee_user_id"],
            ["users.id"],
            name=op.f("fk_alert_states_assignee_user_id_users"),
            ondelete="SET NULL",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_alert_states")),
    )
    op.create_index(op.f("ix_alert_states_tenant_id"), TABLE, ["tenant_id"], unique=False)
    op.create_index("uq_alert_states_tenant_key", TABLE, ["tenant_id", "alert_key"], unique=True)
    op.create_index("ix_alert_states_assignee", TABLE, ["tenant_id", "assignee_user_id"])
    for statement in tenant_rls_sql(TABLE):
        op.execute(statement)
    _extend("notifications", "kind", NOTIFICATION_KIND)


def downgrade() -> None:
    _unforced("notifications", f"DELETE FROM notifications WHERE kind = '{NOTIFICATION_KIND}'")
    _shrink("notifications", "kind", NOTIFICATION_KIND)
    op.drop_index("ix_alert_states_assignee", table_name=TABLE)
    op.drop_index("uq_alert_states_tenant_key", table_name=TABLE)
    op.drop_index(op.f("ix_alert_states_tenant_id"), table_name=TABLE)
    op.drop_table(TABLE)

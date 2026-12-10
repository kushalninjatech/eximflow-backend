"""report schedules: definitions and runs, and the never-automatic approve_report_schedule

Revision ID: 0494
Revises: 0470
Create Date: 2026-12-10

Written by hand (#264, ADR 0393).

- New tenant tables (forced RLS) `report_schedules` (a report or dashboard emailed daily, weekly or
  monthly; its standing approval for outside recipients) and `report_schedule_runs` (one row per
  run, written by the runner).
- Approvals and autonomy policies learn the never-automatic action `approve_report_schedule`: the
  action-type CHECKs are extended from their live values, and the action joins the never-automatic
  lists of `ck_approvals_auto_only_when_allowed` and `ck_autonomy_policies_never_automatic` by
  rewriting their live definitions (the pattern of migrations 0498, 0612 and 0614), so this
  composes with other migrations that add action types in either order.

The downgrade refuses while any report schedule or `approve_report_schedule` approval exists (no
silent loss of a schedule or a decision), then removes exactly what this migration added. FORCE ROW LEVEL SECURITY hides rows
even from the owner, so the count and the clean-up lift it inside this migration's transaction and
put it back.
"""

from __future__ import annotations

import re
from collections.abc import Sequence
from typing import Any

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

from app.db.rls import tenant_rls_sql

revision: str = "0494"
down_revision: str | None = "0470"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

SCHEDULES = "report_schedules"
RUNS = "report_schedule_runs"
STATUSES = ("pending_approval", "active", "paused", "rejected")
RUN_STATUSES = ("sent", "skipped_empty", "failed")
TRIGGERS = ("schedule", "manual")
FORMATS = ("xlsx", "csv", "pdf")
ACTION = "approve_report_schedule"
ACTION_CHECKS = (("approvals", "action_type"), ("autonomy_policies", "action_type"))
# CHECKs that carry the never-automatic list (migrations 0012, 0026, 0498, 0612, 0614), rebuilt in
# their exact form around the list the database holds now.
SENSITIVE = "'government', 'new_recipient'"
NEVER_CHECKS: dict[tuple[str, str], str] = {
    ("approvals", "ck_approvals_auto_only_when_allowed"): (
        "autonomy_policy_id IS NULL OR (action_type NOT IN ({never}) AND "
        f"(recipient_class IS NULL OR recipient_class NOT IN ({SENSITIVE})) AND NOT first_contact)"
    ),
    ("autonomy_policies", "ck_autonomy_policies_never_automatic"): (
        "level = 'always_ask' OR (action_type NOT IN ({never}) "
        f"AND recipient_class NOT IN ({SENSITIVE}))"
    ),
}


def _in(values: Sequence[str]) -> str:
    return ", ".join(f"'{v}'" for v in values)


def _name(table: str, column: str) -> str:
    return f"ck_{table}_{column}_valid"


def _definition(table: str, name: str) -> str:
    return str(
        op.get_bind()
        .execute(
            sa.text(
                "SELECT pg_get_constraintdef(oid) FROM pg_constraint "
                "WHERE conname = :name AND conrelid = CAST(:table AS regclass)"
            ),
            {"name": name, "table": table},
        )
        .scalar_one()
    )


def _live_values(table: str, column: str) -> tuple[str, ...]:
    """The values the column's CHECK allows today (whatever migrations ran before)."""
    return tuple(dict.fromkeys(re.findall(r"'([^']+)'", _definition(table, _name(table, column)))))


def _set(table: str, column: str, values: Sequence[str]) -> None:
    op.execute(f"ALTER TABLE {table} DROP CONSTRAINT IF EXISTS {_name(table, column)}")
    op.execute(
        f"ALTER TABLE {table} ADD CONSTRAINT {_name(table, column)} "
        f"CHECK ({column} IN ({_in(values)}))"
    )


def _replace(table: str, name: str, expression: str) -> None:
    op.execute(f"ALTER TABLE {table} DROP CONSTRAINT {name}")
    op.execute(f"ALTER TABLE {table} ADD CONSTRAINT {name} CHECK ({expression})")


def _never_list(table: str, name: str) -> tuple[str, ...]:
    """The action types the CHECK keeps from running on their own today: the quoted values
    between `action_type` and `recipient_class` in its live definition."""
    definition = _definition(table, name)
    part = definition.split("action_type", 1)[1].split("recipient_class", 1)[0]
    return tuple(dict.fromkeys(re.findall(r"'([^']+)'", part)))


def _unforced(table: str, statement: str) -> None:
    """A statement over every workspace's rows: FORCE RLS is lifted for it, inside this
    migration's transaction."""
    op.execute(f"ALTER TABLE {table} NO FORCE ROW LEVEL SECURITY")
    op.execute(statement)
    op.execute(f"ALTER TABLE {table} FORCE ROW LEVEL SECURITY")


def _count(table: str, where: str = "TRUE") -> int:
    op.execute(f"ALTER TABLE {table} NO FORCE ROW LEVEL SECURITY")
    count = int(
        op.get_bind().execute(sa.text(f"SELECT count(*) FROM {table} WHERE {where}")).scalar_one()
    )
    op.execute(f"ALTER TABLE {table} FORCE ROW LEVEL SECURITY")
    return count


def _base_columns() -> list[sa.Column[Any]]:
    return [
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
    ]


def upgrade() -> None:
    s = SCHEDULES
    op.create_table(
        s,
        sa.Column("name", sa.String(length=120), nullable=False),
        sa.Column("target", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column("cadence", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column("format", sa.String(length=8), nullable=False),
        sa.Column("recipients", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column("subject", sa.String(length=200), nullable=True),
        sa.Column("message", sa.Text(), nullable=True),
        sa.Column("skip_if_empty", sa.Boolean(), server_default=sa.text("false"), nullable=False),
        sa.Column("status", sa.String(length=20), nullable=False),
        sa.Column("approval_id", sa.Uuid(), nullable=True),
        sa.Column("rejection_reason", sa.Text(), nullable=True),
        sa.Column("created_by", sa.Uuid(), nullable=False),
        sa.Column("next_run_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("last_run_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("last_run_status", sa.String(length=16), nullable=True),
        sa.Column("approved_fingerprint", sa.String(length=64), nullable=True),
        *_base_columns(),
        sa.Column("updated_by", sa.Uuid(), nullable=True),
        sa.Column("archived_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("version", sa.Integer(), nullable=False),
        sa.CheckConstraint(f"status IN ({_in(STATUSES)})", name=op.f(f"ck_{s}_status_valid")),
        sa.CheckConstraint("length(trim(name)) > 0", name=op.f(f"ck_{s}_name_not_blank")),
        sa.CheckConstraint(f"format IN ({_in(FORMATS)})", name=op.f(f"ck_{s}_format_valid")),
        sa.PrimaryKeyConstraint("id", name=op.f(f"pk_{s}")),
    )
    op.create_index(op.f(f"ix_{s}_tenant_id"), s, ["tenant_id"])
    op.create_index(
        "ix_report_schedules_due",
        s,
        ["status", "next_run_at"],
        postgresql_where=sa.text("archived_at IS NULL"),
    )
    for stmt in tenant_rls_sql(s):
        op.execute(stmt)

    r = RUNS
    op.create_table(
        r,
        sa.Column("schedule_id", sa.Uuid(), nullable=False),
        sa.Column("ran_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("status", sa.String(length=16), nullable=False),
        sa.Column("recipient_count", sa.Integer(), nullable=False),
        sa.Column("row_count", sa.Integer(), nullable=True),
        sa.Column("file_name", sa.String(length=200), nullable=True),
        sa.Column("error", sa.Text(), nullable=True),
        sa.Column("trigger", sa.String(length=8), nullable=False),
        *_base_columns(),
        sa.CheckConstraint(f"status IN ({_in(RUN_STATUSES)})", name=op.f(f"ck_{r}_status_valid")),
        sa.CheckConstraint(f"trigger IN ({_in(TRIGGERS)})", name=op.f(f"ck_{r}_trigger_valid")),
        sa.ForeignKeyConstraint(
            ["schedule_id"],
            [f"{s}.id"],
            name=op.f(f"fk_{r}_schedule_id_{s}"),
            ondelete="RESTRICT",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f(f"pk_{r}")),
    )
    op.create_index(op.f(f"ix_{r}_tenant_id"), r, ["tenant_id"])
    op.create_index("ix_report_schedule_runs_schedule", r, ["schedule_id", sa.text("ran_at DESC")])
    for stmt in tenant_rls_sql(r):
        op.execute(stmt)

    for table, column in ACTION_CHECKS:
        current = _live_values(table, column)
        if ACTION not in current:
            _set(table, column, (*current, ACTION))
    for (table, name), expression in NEVER_CHECKS.items():
        never = _never_list(table, name)
        if ACTION not in never:
            _replace(table, name, expression.format(never=_in((*never, ACTION))))


def downgrade() -> None:
    schedules = _count(SCHEDULES)
    approvals = _count("approvals", f"action_type = '{ACTION}'")
    if schedules or approvals:
        raise RuntimeError(
            f"Migration 0494 can't be downgraded: {schedules} report schedule(s) and {approvals} "
            f"'{ACTION}' approval(s) exist. Remove them first; nothing was changed."
        )

    # What only this migration allows goes first, then exactly that value leaves the constraints
    # (values other modules added stay).
    _unforced("autonomy_policies", f"DELETE FROM autonomy_policies WHERE action_type = '{ACTION}'")
    for (table, name), expression in NEVER_CHECKS.items():
        never = _never_list(table, name)
        if ACTION in never:
            _replace(
                table, name, expression.format(never=_in(tuple(v for v in never if v != ACTION)))
            )
    for table, column in ACTION_CHECKS:
        _set(table, column, tuple(v for v in _live_values(table, column) if v != ACTION))

    op.drop_index("ix_report_schedule_runs_schedule", table_name=RUNS)
    op.drop_index(op.f(f"ix_{RUNS}_tenant_id"), table_name=RUNS)
    op.drop_table(RUNS)
    op.drop_index("ix_report_schedules_due", table_name=SCHEDULES)
    op.drop_index(op.f(f"ix_{SCHEDULES}_tenant_id"), table_name=SCHEDULES)
    op.drop_table(SCHEDULES)

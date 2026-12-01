"""desk runtime: desk cases, their links and turns; record changes proposed by AI

Revision ID: 0120
Revises: 0057
Create Date: 2026-12-02

ADR 0210 §4, ADR 0211 (wave AG1, `desk-runtime`).

- `desk_cases` (tenant): one desk on one record, its open items, next wake and monthly budget.
- `desk_case_links` (tenant): records whose changes wake a case.
- `desk_turns` (tenant, range-partitioned by month like `ai_runs`, with a DEFAULT partition and
  `ensure_desk_turn_partitions`, which maintenance calls): the append-only turn log.
- `approvals.desk_case_id` / `desk_turn_id`: the case and turn that proposed it.
- Action type `apply_record_change` (approvals and autonomy policies).

The action-type CHECK lists are extended from what the database allows *now* (other modules add
values in parallel migrations), and the downgrade removes only the value added here. The new
tables take the record kinds the record framework allows at this point (`file_links`).
"""

from __future__ import annotations

import re
from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

from app.db.rls import APP_ROLE, TENANT_PREDICATE, tenant_rls_sql

revision: str = "0120"
down_revision: str | None = "0057"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

NEW_TABLES = ("desk_cases", "desk_case_links", "desk_turns")
ACTION = "apply_record_change"
# Values this migration adds to CHECK constraints other modules extend too.
ADDED: dict[tuple[str, str], tuple[str, ...]] = {
    ("approvals", "action_type"): (ACTION,),
    ("autonomy_policies", "action_type"): (ACTION,),
}
SUBJECT_SOURCE = ("file_links", "subject_type")

DESKS = ("documentation", "logistics", "collections", "sales")
CASE_STATUSES = ("active", "paused", "closed")
LINK_ROLES = ("subject", "linked", "handoff")
TRIGGERS = ("opened", "event", "timer", "person", "replan", "handoff")
TURN_STATUSES = ("completed", "stale", "deferred", "failed", "skipped", "needs_review")
SELECTION_SOURCES = ("default", "model", "none")

_PREDICATE_LITERAL = "'" + TENANT_PREDICATE.replace("'", "''") + "'"

# Monthly partitions of `desk_turns` (as `ensure_log_partitions`, migration 0020): a month whose
# rows already sit in the DEFAULT partition is skipped and stays there.
ENSURE_PARTITIONS = f"""
CREATE FUNCTION ensure_desk_turn_partitions(p_from date, p_months integer)
RETURNS integer
LANGUAGE plpgsql
SECURITY DEFINER
SET search_path = public, pg_temp
AS $fn$
DECLARE
  month_start date;
  month_end date;
  part text;
  created integer := 0;
BEGIN
  IF p_months < 1 OR p_months > 24 THEN
    RAISE EXCEPTION 'p_months must be between 1 and 24, got %', p_months;
  END IF;
  FOR i IN 0 .. p_months - 1 LOOP
    month_start := (date_trunc('month', p_from) + make_interval(months => i))::date;
    month_end := (month_start + interval '1 month')::date;
    part := format('desk_turns_p%s', to_char(month_start, 'YYYYMM'));
    IF to_regclass(part) IS NULL THEN
      BEGIN
        EXECUTE format(
          'CREATE TABLE %I PARTITION OF desk_turns FOR VALUES FROM (%L) TO (%L)',
          part,
          to_char(month_start, 'YYYY-MM-DD') || ' 00:00:00+00',
          to_char(month_end, 'YYYY-MM-DD') || ' 00:00:00+00'
        );
        EXECUTE format('ALTER TABLE %I ENABLE ROW LEVEL SECURITY', part);
        EXECUTE format('ALTER TABLE %I FORCE ROW LEVEL SECURITY', part);
        EXECUTE format(
          'CREATE POLICY tenant_isolation ON %I USING (%s) WITH CHECK (%s)',
          part, {_PREDICATE_LITERAL}, {_PREDICATE_LITERAL}
        );
        created := created + 1;
      EXCEPTION WHEN check_violation THEN
        NULL;  -- this month's rows already sit in the DEFAULT partition: leave them there
      END;
    END IF;
  END LOOP;
  RETURN created;
END
$fn$
"""


def _in(values: Sequence[str]) -> str:
    return ", ".join(f"'{v}'" for v in values)


def _name(table: str, column: str) -> str:
    return f"ck_{table}_{column}_valid"


def _live_values(table: str, column: str) -> tuple[str, ...]:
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
    return tuple(dict.fromkeys(re.findall(r"'([^']+)'", str(definition))))


def _set(table: str, column: str, values: Sequence[str]) -> None:
    op.execute(f"ALTER TABLE {table} DROP CONSTRAINT IF EXISTS {_name(table, column)}")
    op.execute(
        f"ALTER TABLE {table} ADD CONSTRAINT {_name(table, column)} "
        f"CHECK ({column} IN ({_in(values)}))"
    )


def _unforced(table: str, statement: str) -> None:
    """A statement over every tenant's rows: FORCE RLS hides them even from the owner, so it is
    lifted for this one statement, inside the migration's transaction."""
    op.execute(f"ALTER TABLE {table} NO FORCE ROW LEVEL SECURITY")
    op.execute(statement)
    op.execute(f"ALTER TABLE {table} FORCE ROW LEVEL SECURITY")


def _partition_rls(table: str) -> list[str]:
    return [
        f"ALTER TABLE {table} ENABLE ROW LEVEL SECURITY",
        f"ALTER TABLE {table} FORCE ROW LEVEL SECURITY",
        f"CREATE POLICY tenant_isolation ON {table} "
        f"USING ({TENANT_PREDICATE}) WITH CHECK ({TENANT_PREDICATE})",
    ]


def _timestamp(name: str, *, nullable: bool = False, now: bool = False) -> sa.Column[object]:
    return sa.Column(
        name,
        sa.DateTime(timezone=True),
        server_default=sa.text("now()") if now else None,
        nullable=nullable,
    )


def upgrade() -> None:
    subject_types = _live_values(*SUBJECT_SOURCE)
    op.create_table(
        "desk_cases",
        sa.Column("desk", sa.String(length=24), nullable=False),
        sa.Column("subject_type", sa.String(length=40), nullable=False),
        sa.Column("subject_id", sa.Uuid(), nullable=False),
        sa.Column("status", sa.String(length=16), nullable=False),
        sa.Column("open_items", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        _timestamp("next_wake_at", nullable=True),
        sa.Column("last_turn_id", sa.Uuid(), nullable=True),
        _timestamp("last_turn_at", nullable=True),
        sa.Column("last_turn_status", sa.String(length=16), nullable=True),
        sa.Column("turn_count", sa.Integer(), server_default="0", nullable=False),
        sa.Column(
            "budget_usd_month",
            sa.Numeric(precision=18, scale=4),
            server_default=sa.text("0.5000"),
            nullable=False,
        ),
        _timestamp("paused_at", nullable=True),
        sa.Column("paused_by", sa.Uuid(), nullable=True),
        sa.Column("pause_reason", sa.String(length=500), nullable=True),
        _timestamp("closed_at", nullable=True),
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("tenant_id", sa.Uuid(), nullable=False),
        _timestamp("created_at", now=True),
        _timestamp("updated_at", now=True),
        sa.Column("version", sa.Integer(), nullable=False),
        sa.CheckConstraint(f"desk IN ({_in(DESKS)})", name=op.f("ck_desk_cases_desk_valid")),
        sa.CheckConstraint(
            f"subject_type IN ({_in(subject_types)})",
            name=op.f("ck_desk_cases_subject_type_valid"),
        ),
        sa.CheckConstraint(
            f"status IN ({_in(CASE_STATUSES)})", name=op.f("ck_desk_cases_status_valid")
        ),
        sa.CheckConstraint(
            f"last_turn_status IS NULL OR last_turn_status IN ({_in(TURN_STATUSES)})",
            name=op.f("ck_desk_cases_last_turn_status_valid"),
        ),
        sa.CheckConstraint("budget_usd_month >= 0", name=op.f("ck_desk_cases_budget_not_negative")),
        sa.CheckConstraint("turn_count >= 0", name=op.f("ck_desk_cases_turn_count_not_negative")),
        sa.CheckConstraint(
            "(status = 'paused') = (paused_at IS NOT NULL)",
            name=op.f("ck_desk_cases_paused_has_time"),
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_desk_cases")),
        sa.UniqueConstraint(
            "tenant_id",
            "desk",
            "subject_type",
            "subject_id",
            name=op.f("uq_desk_cases_tenant_id"),
        ),
    )
    op.create_index(op.f("ix_desk_cases_tenant_id"), "desk_cases", ["tenant_id"])
    op.create_index(
        "ix_desk_cases_subject", "desk_cases", ["tenant_id", "subject_type", "subject_id"]
    )
    op.create_index("ix_desk_cases_status", "desk_cases", ["tenant_id", "status", "updated_at"])

    op.create_table(
        "desk_case_links",
        sa.Column("case_id", sa.Uuid(), nullable=False),
        sa.Column("subject_type", sa.String(length=40), nullable=False),
        sa.Column("subject_id", sa.Uuid(), nullable=False),
        sa.Column("role", sa.String(length=16), nullable=False),
        _timestamp("created_at", now=True),
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("tenant_id", sa.Uuid(), nullable=False),
        sa.CheckConstraint(
            "subject_type ~ '^[a-z][a-z_]{1,39}$'",
            name=op.f("ck_desk_case_links_subject_type_format"),
        ),
        sa.CheckConstraint(
            f"role IN ({_in(LINK_ROLES)})", name=op.f("ck_desk_case_links_role_valid")
        ),
        sa.ForeignKeyConstraint(
            ["case_id"],
            ["desk_cases.id"],
            name=op.f("fk_desk_case_links_case_id_desk_cases"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_desk_case_links")),
        sa.UniqueConstraint(
            "case_id", "subject_type", "subject_id", name=op.f("uq_desk_case_links_case_id")
        ),
    )
    op.create_index(op.f("ix_desk_case_links_tenant_id"), "desk_case_links", ["tenant_id"])
    op.create_index(
        "ix_desk_case_links_subject",
        "desk_case_links",
        ["tenant_id", "subject_type", "subject_id"],
    )

    op.create_table(
        "desk_turns",
        sa.Column("id", sa.Uuid(), nullable=False),
        _timestamp("created_at", now=True),
        sa.Column("case_id", sa.Uuid(), nullable=False),
        sa.Column("desk", sa.String(length=24), nullable=False),
        sa.Column("seq", sa.Integer(), nullable=False),
        sa.Column("trigger", sa.String(length=16), nullable=False),
        sa.Column("trigger_ref", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column("status", sa.String(length=16), nullable=False),
        sa.Column("status_reason", sa.String(length=64), nullable=True),
        sa.Column("snapshot_hash", sa.String(length=64), nullable=True),
        sa.Column("record_versions", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column("items", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column("candidates", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column("selection", postgresql.JSONB(astext_type=sa.Text()), nullable=True),
        sa.Column("selection_source", sa.String(length=16), nullable=False),
        sa.Column("results", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column("ai_run_id", sa.Uuid(), nullable=True),
        sa.Column("cost_usd", sa.Numeric(precision=18, scale=8), nullable=False),
        _timestamp("started_at"),
        _timestamp("finished_at"),
        sa.Column("tenant_id", sa.Uuid(), nullable=False),
        sa.CheckConstraint(f"desk IN ({_in(DESKS)})", name=op.f("ck_desk_turns_desk_valid")),
        sa.CheckConstraint(
            f"trigger IN ({_in(TRIGGERS)})", name=op.f("ck_desk_turns_trigger_valid")
        ),
        sa.CheckConstraint(
            f"status IN ({_in(TURN_STATUSES)})", name=op.f("ck_desk_turns_status_valid")
        ),
        sa.CheckConstraint(
            f"selection_source IN ({_in(SELECTION_SOURCES)})",
            name=op.f("ck_desk_turns_selection_source_valid"),
        ),
        sa.CheckConstraint("seq >= 1", name=op.f("ck_desk_turns_seq_positive")),
        sa.CheckConstraint("cost_usd >= 0", name=op.f("ck_desk_turns_cost_not_negative")),
        sa.ForeignKeyConstraint(
            ["case_id"],
            ["desk_cases.id"],
            name=op.f("fk_desk_turns_case_id_desk_cases"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", "created_at", name=op.f("pk_desk_turns")),
        postgresql_partition_by="RANGE (created_at)",
    )
    op.create_index(op.f("ix_desk_turns_tenant_id"), "desk_turns", ["tenant_id"])
    op.create_index("ix_desk_turns_case", "desk_turns", ["case_id", "created_at"])
    op.create_index("ix_desk_turns_id", "desk_turns", ["id"])

    for table in NEW_TABLES:
        for statement in tenant_rls_sql(table):
            op.execute(statement)
    op.execute("CREATE TABLE desk_turns_default PARTITION OF desk_turns DEFAULT")
    for statement in _partition_rls("desk_turns_default"):
        op.execute(statement)
    op.execute(ENSURE_PARTITIONS)
    op.execute("REVOKE ALL ON FUNCTION ensure_desk_turn_partitions(date, integer) FROM PUBLIC")
    op.execute(
        f"GRANT EXECUTE ON FUNCTION ensure_desk_turn_partitions(date, integer) TO {APP_ROLE}"
    )
    op.execute("SELECT ensure_desk_turn_partitions(date_trunc('month', now())::date, 2)")

    # ------------------------------------------------------------ approvals proposed by a desk
    op.add_column("approvals", sa.Column("desk_case_id", sa.Uuid(), nullable=True))
    op.add_column("approvals", sa.Column("desk_turn_id", sa.Uuid(), nullable=True))
    op.create_foreign_key(
        op.f("fk_approvals_desk_case_id_desk_cases"),
        "approvals",
        "desk_cases",
        ["desk_case_id"],
        ["id"],
        ondelete="RESTRICT",
    )
    op.create_index(
        "ix_approvals_desk_case_id",
        "approvals",
        ["desk_case_id"],
        postgresql_where=sa.text("desk_case_id IS NOT NULL"),
    )
    op.create_check_constraint(
        op.f("ck_approvals_desk_turn_has_case"),
        "approvals",
        "desk_turn_id IS NULL OR desk_case_id IS NOT NULL",
    )

    for (table, column), values in ADDED.items():
        current = _live_values(table, column)
        _set(table, column, (*current, *(v for v in values if v not in current)))


def downgrade() -> None:
    # Rows only the value added here allows go first; then exactly that value leaves the
    # constraints, and values other modules added stay.
    _unforced("approvals", f"DELETE FROM approvals WHERE action_type = '{ACTION}'")
    _unforced("autonomy_policies", f"DELETE FROM autonomy_policies WHERE action_type = '{ACTION}'")
    _unforced("timers", "DELETE FROM timers WHERE kind = 'desk.wake'")
    for (table, column), values in ADDED.items():
        _set(table, column, tuple(v for v in _live_values(table, column) if v not in values))

    op.drop_constraint(op.f("ck_approvals_desk_turn_has_case"), "approvals", type_="check")
    op.drop_index(
        "ix_approvals_desk_case_id",
        table_name="approvals",
        postgresql_where=sa.text("desk_case_id IS NOT NULL"),
    )
    op.drop_constraint(
        op.f("fk_approvals_desk_case_id_desk_cases"), "approvals", type_="foreignkey"
    )
    op.drop_column("approvals", "desk_turn_id")
    op.drop_column("approvals", "desk_case_id")

    op.execute("DROP FUNCTION IF EXISTS ensure_desk_turn_partitions(date, integer)")
    for table in reversed(NEW_TABLES):
        op.execute(f"DROP TABLE IF EXISTS {table} CASCADE")

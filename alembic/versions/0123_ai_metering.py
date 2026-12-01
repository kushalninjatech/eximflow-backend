"""ai metering: AI usage events (monthly partitions), monthly rollups and allowances

Revision ID: 0123
Revises: 0057
Create Date: 2026-12-02

ADR 0214 (ADR 0210 §9). Three tenant tables with forced RLS:

- `ai_usage_events`, range-partitioned by month on `occurred_at` with a DEFAULT partition;
  monthly partitions come from `ensure_ai_usage_partitions(from, months)`, a SECURITY DEFINER
  function owned by the migration role (the pattern of migrations 0004 and 0020, including the
  skip of a month whose rows already sit in DEFAULT);
- `ai_usage_monthly`, one row per period and meter;
- `ai_usage_allowances`, one row per meter.

Two shared CHECK lists gain a value, extended from what the database allows *now* (other modules
add values from the same parent) and narrowed on downgrade by exactly these values:
`approvals.route_reason` + `allowance_exhausted` (an action that would have run on its own waits
for a person while the automatic-actions allowance is used up), and `notifications.kind` +
`ai_allowance` (the 80% and 100% notices).
"""

from __future__ import annotations

import re
from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

from app.db.rls import APP_ROLE, TENANT_PREDICATE, tenant_rls_sql

revision: str = "0123"
down_revision: str | None = "0057"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

# Frozen copies of the StrEnums in app/core/ai_usage.py at the time of this migration.
METERS = (
    "document_pages_read",
    "messages_analysed",
    "ai_drafts",
    "autonomous_actions",
    "assistant_questions",
    "voice_minutes",
    "ai_managed_records",
    "external_agent_calls",
    "tracked_containers",
)
UNITS = (
    "page",
    "message",
    "draft",
    "action",
    "question",
    "minute",
    "record_month",
    "call",
    "container_month",
)
BEHAVIOURS = ("pause", "continue")

# Values this migration adds to CHECK constraints other modules extend too.
ADDED: dict[tuple[str, str], tuple[str, ...]] = {
    ("approvals", "route_reason"): ("allowance_exhausted",),
    ("notifications", "kind"): ("ai_allowance",),
}

FIRST_PARTITION = "2026-11-01"
INITIAL_MONTHS = 15
TABLES = ("ai_usage_events", "ai_usage_monthly", "ai_usage_allowances")


def _in(values: Sequence[str]) -> str:
    return ", ".join(f"'{v}'" for v in values)


EVENTS = f"""
CREATE TABLE ai_usage_events (
  id uuid NOT NULL,
  occurred_at timestamptz NOT NULL,
  tenant_id uuid NOT NULL,
  period date NOT NULL,
  meter varchar(40) NOT NULL,
  unit varchar(20) NOT NULL,
  quantity numeric(18, 4) NOT NULL,
  overage_quantity numeric(18, 4) NOT NULL DEFAULT 0,
  feature varchar(40),
  subject_type varchar(40),
  subject_id uuid,
  ai_run_ids uuid[] NOT NULL DEFAULT '{{}}',
  idempotency_key varchar(200) NOT NULL,
  actor_type varchar(20) NOT NULL,
  CONSTRAINT pk_ai_usage_events PRIMARY KEY (id, occurred_at),
  CONSTRAINT ck_ai_usage_events_meter_valid CHECK (meter IN ({_in(METERS)})),
  CONSTRAINT ck_ai_usage_events_unit_valid CHECK (unit IN ({_in(UNITS)})),
  CONSTRAINT ck_ai_usage_events_quantity_positive CHECK (quantity > 0),
  CONSTRAINT ck_ai_usage_events_overage_valid CHECK (
    overage_quantity >= 0 AND overage_quantity <= quantity
  ),
  CONSTRAINT ck_ai_usage_events_period_first_day CHECK (EXTRACT(DAY FROM period) = 1)
) PARTITION BY RANGE (occurred_at)
"""

_PREDICATE_LITERAL = "'" + TENANT_PREDICATE.replace("'", "''") + "'"

# Same shape as migration 0020's `_ensure_partitions_sql` (migrations never import each other).
ENSURE_PARTITIONS = f"""
CREATE FUNCTION ensure_ai_usage_partitions(p_from date, p_months integer)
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
    part := format('ai_usage_events_p%s', to_char(month_start, 'YYYYMM'));
    IF to_regclass(part) IS NULL THEN
      BEGIN
        EXECUTE format(
          'CREATE TABLE %I PARTITION OF ai_usage_events FOR VALUES FROM (%L) TO (%L)',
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


def _partition_rls(table: str) -> list[str]:
    return [
        f"ALTER TABLE {table} ENABLE ROW LEVEL SECURITY",
        f"ALTER TABLE {table} FORCE ROW LEVEL SECURITY",
        f"CREATE POLICY tenant_isolation ON {table} "
        f"USING ({TENANT_PREDICATE}) WITH CHECK ({TENANT_PREDICATE})",
    ]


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


def upgrade() -> None:
    op.execute(EVENTS)
    op.execute("CREATE INDEX ix_ai_usage_events_tenant_id ON ai_usage_events (tenant_id)")
    op.execute(
        "CREATE INDEX ix_ai_usage_events_idempotency_key "
        "ON ai_usage_events (tenant_id, idempotency_key)"
    )
    op.execute(
        "CREATE INDEX ix_ai_usage_events_period_meter ON ai_usage_events (tenant_id, period, meter)"
    )
    for stmt in tenant_rls_sql("ai_usage_events"):
        op.execute(stmt)
    op.execute("CREATE TABLE ai_usage_events_default PARTITION OF ai_usage_events DEFAULT")
    for stmt in _partition_rls("ai_usage_events_default"):
        op.execute(stmt)

    op.create_table(
        "ai_usage_monthly",
        sa.Column("period", sa.Date(), nullable=False),
        sa.Column("meter", sa.String(length=40), nullable=False),
        sa.Column("quantity", sa.Numeric(18, 4), server_default="0", nullable=False),
        sa.Column("overage_quantity", sa.Numeric(18, 4), server_default="0", nullable=False),
        sa.Column("events", sa.Integer(), server_default="0", nullable=False),
        sa.Column("cost_usd", sa.Numeric(18, 8), server_default="0", nullable=False),
        sa.Column("warned_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("exhausted_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("rolled_up_at", sa.DateTime(timezone=True), nullable=True),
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
        sa.CheckConstraint(
            f"meter IN ({_in(METERS)})", name=op.f("ck_ai_usage_monthly_meter_valid")
        ),
        sa.CheckConstraint(
            "quantity >= 0 AND overage_quantity >= 0 AND overage_quantity <= quantity"
            " AND events >= 0 AND cost_usd >= 0",
            name=op.f("ck_ai_usage_monthly_amounts_valid"),
        ),
        sa.CheckConstraint(
            "EXTRACT(DAY FROM period) = 1", name=op.f("ck_ai_usage_monthly_period_first_day")
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_ai_usage_monthly")),
    )
    op.create_index(
        op.f("ix_ai_usage_monthly_tenant_id"), "ai_usage_monthly", ["tenant_id"], unique=False
    )
    op.create_index(
        "uq_ai_usage_monthly_period_meter",
        "ai_usage_monthly",
        ["tenant_id", "period", "meter"],
        unique=True,
    )

    op.create_table(
        "ai_usage_allowances",
        sa.Column("meter", sa.String(length=40), nullable=False),
        sa.Column("included_quantity", sa.Numeric(18, 4), nullable=True),
        sa.Column("behaviour", sa.String(length=20), server_default="pause", nullable=False),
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
        sa.CheckConstraint(
            f"meter IN ({_in(METERS)})", name=op.f("ck_ai_usage_allowances_meter_valid")
        ),
        sa.CheckConstraint(
            f"behaviour IN ({_in(BEHAVIOURS)})", name=op.f("ck_ai_usage_allowances_behaviour_valid")
        ),
        sa.CheckConstraint(
            "included_quantity IS NULL OR included_quantity >= 0",
            name=op.f("ck_ai_usage_allowances_included_not_negative"),
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_ai_usage_allowances")),
    )
    op.create_index(
        op.f("ix_ai_usage_allowances_tenant_id"),
        "ai_usage_allowances",
        ["tenant_id"],
        unique=False,
    )
    op.create_index(
        "uq_ai_usage_allowances_meter", "ai_usage_allowances", ["tenant_id", "meter"], unique=True
    )
    for table in ("ai_usage_monthly", "ai_usage_allowances"):
        for stmt in tenant_rls_sql(table):
            op.execute(stmt)

    op.execute(ENSURE_PARTITIONS)
    op.execute("REVOKE ALL ON FUNCTION ensure_ai_usage_partitions(date, integer) FROM PUBLIC")
    op.execute(f"GRANT EXECUTE ON FUNCTION ensure_ai_usage_partitions(date, integer) TO {APP_ROLE}")
    op.execute(f"SELECT ensure_ai_usage_partitions(DATE '{FIRST_PARTITION}', {INITIAL_MONTHS})")

    for (table, column), values in ADDED.items():
        live = _live_values(table, column)
        _set(table, column, (*live, *(v for v in values if v not in live)))


def downgrade() -> None:
    # Rows only the values added here allow go first: AI allowance notices are deleted (they are
    # derived from usage that leaves with these tables); approvals keep their history with the
    # nearest older reason. Then exactly those values leave the constraints.
    _unforced("notifications", "DELETE FROM notifications WHERE kind = 'ai_allowance'")
    _unforced(
        "approvals",
        "UPDATE approvals SET route_reason = 'conditions_not_met' "
        "WHERE route_reason = 'allowance_exhausted'",
    )
    for (table, column), values in ADDED.items():
        _set(table, column, tuple(v for v in _live_values(table, column) if v not in values))
    op.execute("DROP FUNCTION IF EXISTS ensure_ai_usage_partitions(date, integer)")
    for table in reversed(TABLES):
        op.execute(f"DROP TABLE IF EXISTS {table} CASCADE")

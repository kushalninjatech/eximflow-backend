"""shadow mode: AI feature modes, shadow runs (monthly partitions), shadow matches, daily AI job
metrics, document reading in shadow

Revision ID: 0121
Revises: 0073
Create Date: 2026-12-02

ADR 0212 (AG1.2, implements ADR 0210 §6).

- `ai_feature_settings.mode` (`off|shadow|on`, NULL on older rows: `on` when enabled) and a CHECK
  that it agrees with `enabled`.
- `shadow_runs` (tenant RLS, range-partitioned by month with a DEFAULT partition, like
  `messages`): what a job would have done in shadow mode. `ensure_shadow_partitions(from, months)`
  is a SECURITY DEFINER function the maintenance task calls (ADR 0042).
- `shadow_matches` (tenant RLS): one verdict per compared run, deleted with its run by retention
  (no foreign key: one into a partitioned table becomes a constraint per partition).
- `ai_job_metrics_daily` (tenant RLS): counts and rates per day, job, action and recipient class.
- `purge_shadow_runs(before, max)`: SECURITY DEFINER, owned by the scheduler role (BYPASSRLS),
  deletes runs older than the retention window (matches go with them) and returns a count only.
- `extraction_runs.trigger` gains `shadow`. The CHECK is extended from what the database allows
  *now* (other branches add values from the same parent) and the downgrade removes only `shadow`.
"""

from __future__ import annotations

import re
from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

from app.db.rls import APP_ROLE, SCHEDULER_ROLE, TENANT_PREDICATE, tenant_rls_sql

revision: str = "0121"
down_revision: str | None = "0073"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

JOBS = (
    "document_reading",
    "intake_linking",
    "intake_intent",
    "follow_ups",
    "payment_matching",
    "freight_quote_reading",
    "buyer_updates",
)
VERDICTS = ("match", "partial", "miss", "false_positive", "no_human_action")
METRICS = (
    "runs",
    "compared",
    "match",
    "partial",
    "miss",
    "false_positive",
    "no_human_action",
    "critical_errors",
    "match_rate",
    "field_accuracy",
    "critical_error_rate",
)
MODES = ("off", "shadow", "on")
FIRST_PARTITION = "2026-12-01"
INITIAL_MONTHS = 4

# Values this migration adds to CHECK constraints other modules extend too.
ADDED: dict[tuple[str, str], tuple[str, ...]] = {
    ("extraction_runs", "trigger"): ("shadow",),
}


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


def _set_check(table: str, column: str, values: Sequence[str]) -> None:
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


_PREDICATE_LITERAL = "'" + TENANT_PREDICATE.replace("'", "''") + "'"

# Same shape as the maintenance functions of migration 0020: a month whose rows already sit in
# the DEFAULT partition is skipped (left there) instead of failing.
ENSURE_PARTITIONS = f"""
CREATE FUNCTION ensure_shadow_partitions(p_from date, p_months integer)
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
    part := format('shadow_runs_p%s', to_char(month_start, 'YYYYMM'));
    IF to_regclass(part) IS NULL THEN
      BEGIN
        EXECUTE format(
          'CREATE TABLE %I PARTITION OF shadow_runs FOR VALUES FROM (%L) TO (%L)',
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

# Owned by the scheduler role (BYPASSRLS): retention deletes across tenants and returns a count
# only, never row contents (ADR 0009 §6). A run's match goes with it (same statement).
PURGE_SHADOW_RUNS = """
CREATE FUNCTION purge_shadow_runs(p_before timestamptz, p_max integer)
RETURNS integer LANGUAGE plpgsql SECURITY DEFINER
SET search_path = public, pg_temp AS $fn$
DECLARE
  n integer;
BEGIN
  WITH gone AS (
    DELETE FROM shadow_runs WHERE (id, created_at) IN (
      SELECT id, created_at FROM shadow_runs
      WHERE created_at < p_before
      ORDER BY created_at
      LIMIT greatest(p_max, 0)
    )
    RETURNING id
  ), matches AS (
    -- A data-modifying WITH runs once whether or not the main query reads it.
    DELETE FROM shadow_matches WHERE shadow_run_id IN (SELECT id FROM gone) RETURNING 1
  )
  SELECT count(*) INTO n FROM gone;
  RETURN n;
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


def upgrade() -> None:
    # ------------------------------------------------------------ feature modes
    op.add_column("ai_feature_settings", sa.Column("mode", sa.String(length=8), nullable=True))
    op.create_check_constraint(
        op.f("ck_ai_feature_settings_mode_valid"),
        "ai_feature_settings",
        f"mode IS NULL OR mode IN ({_in(MODES)})",
    )
    op.create_check_constraint(
        op.f("ck_ai_feature_settings_mode_matches_enabled"),
        "ai_feature_settings",
        "mode IS NULL OR enabled = (mode <> 'off')",
    )

    # ------------------------------------------------------------ document reading in shadow
    for (table, column), ours in ADDED.items():
        _set_check(table, column, (*_live_values(table, column), *ours))

    # ------------------------------------------------------------ shadow runs (partitioned)
    op.create_table(
        "shadow_runs",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column("job", sa.String(length=40), nullable=False),
        sa.Column("subject_type", sa.String(length=40), nullable=False),
        sa.Column("subject_id", sa.Uuid(), nullable=False),
        sa.Column("action_type", sa.String(length=40), nullable=True),
        sa.Column("recipient_class", sa.String(length=32), nullable=True),
        sa.Column("output", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column("context", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column("ai_run_ids", postgresql.ARRAY(sa.Uuid()), nullable=False),
        sa.Column("model", sa.String(length=100), nullable=True),
        sa.Column("prompt_version", sa.String(length=64), nullable=True),
        sa.Column("confidence", sa.Numeric(precision=5, scale=4), nullable=True),
        sa.Column("dedupe_key", sa.String(length=200), nullable=False),
        sa.Column("observe_until", sa.DateTime(timezone=True), nullable=False),
        sa.Column("status", sa.String(length=16), nullable=False),
        sa.Column("compared_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("tenant_id", sa.Uuid(), nullable=False),
        sa.CheckConstraint(f"job IN ({_in(JOBS)})", name=op.f("ck_shadow_runs_job_valid")),
        sa.CheckConstraint(
            "status IN ('pending', 'compared')", name=op.f("ck_shadow_runs_status_valid")
        ),
        sa.CheckConstraint(
            "confidence IS NULL OR (confidence >= 0 AND confidence <= 1)",
            name=op.f("ck_shadow_runs_confidence_range"),
        ),
        sa.PrimaryKeyConstraint("id", "created_at", name=op.f("pk_shadow_runs")),
        postgresql_partition_by="RANGE (created_at)",
    )
    op.create_index(
        "ix_shadow_runs_dedupe", "shadow_runs", ["tenant_id", "dedupe_key"], unique=False
    )
    op.create_index("ix_shadow_runs_id", "shadow_runs", ["id"], unique=False)
    op.create_index(
        "ix_shadow_runs_job", "shadow_runs", ["tenant_id", "job", "created_at"], unique=False
    )
    op.create_index(
        "ix_shadow_runs_pending",
        "shadow_runs",
        ["tenant_id", "status", "created_at"],
        unique=False,
    )
    op.create_index(
        "ix_shadow_runs_subject",
        "shadow_runs",
        ["tenant_id", "subject_type", "subject_id"],
        unique=False,
    )
    op.create_index(op.f("ix_shadow_runs_tenant_id"), "shadow_runs", ["tenant_id"], unique=False)

    # ------------------------------------------------------------ shadow matches
    op.create_table(
        "shadow_matches",
        sa.Column("shadow_run_id", sa.Uuid(), nullable=False),
        sa.Column("run_created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("job", sa.String(length=40), nullable=False),
        sa.Column("action_type", sa.String(length=40), nullable=True),
        sa.Column("recipient_class", sa.String(length=32), nullable=True),
        sa.Column("verdict", sa.String(length=20), nullable=False),
        sa.Column("critical_error", sa.Boolean(), nullable=False),
        sa.Column("field_scores", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column("fields_scored", sa.Integer(), nullable=False),
        sa.Column("fields_matched", sa.Integer(), nullable=False),
        sa.Column("details", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column("human_action_at", sa.DateTime(timezone=True), nullable=True),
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
        sa.CheckConstraint(f"job IN ({_in(JOBS)})", name=op.f("ck_shadow_matches_job_valid")),
        sa.CheckConstraint(
            f"verdict IN ({_in(VERDICTS)})", name=op.f("ck_shadow_matches_verdict_valid")
        ),
        sa.CheckConstraint(
            "fields_matched >= 0 AND fields_scored >= fields_matched",
            name=op.f("ck_shadow_matches_field_counts"),
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_shadow_matches")),
        sa.UniqueConstraint("tenant_id", "shadow_run_id", name="uq_shadow_matches_run"),
    )
    op.create_index(
        "ix_shadow_matches_critical",
        "shadow_matches",
        ["tenant_id", "action_type", "recipient_class", "id"],
        unique=False,
    )
    op.create_index(
        "ix_shadow_matches_job_day",
        "shadow_matches",
        ["tenant_id", "job", "run_created_at"],
        unique=False,
    )
    op.create_index(
        op.f("ix_shadow_matches_tenant_id"), "shadow_matches", ["tenant_id"], unique=False
    )

    # ------------------------------------------------------------ daily metrics
    op.create_table(
        "ai_job_metrics_daily",
        sa.Column("day", sa.Date(), nullable=False),
        sa.Column("job", sa.String(length=40), nullable=False),
        sa.Column("action_type", sa.String(length=40), nullable=False),
        sa.Column("recipient_class", sa.String(length=32), nullable=False),
        sa.Column("metric", sa.String(length=40), nullable=False),
        sa.Column("value", sa.Numeric(precision=18, scale=6), nullable=False),
        sa.Column("n", sa.Integer(), nullable=False),
        sa.Column("successes", sa.Integer(), nullable=False),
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
        sa.CheckConstraint(f"job IN ({_in(JOBS)})", name=op.f("ck_ai_job_metrics_daily_job_valid")),
        sa.CheckConstraint(
            f"metric IN ({_in(METRICS)})", name=op.f("ck_ai_job_metrics_daily_metric_valid")
        ),
        sa.CheckConstraint(
            "n >= 0 AND successes >= 0 AND successes <= n",
            name=op.f("ck_ai_job_metrics_daily_counts"),
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_ai_job_metrics_daily")),
        sa.UniqueConstraint(
            "tenant_id",
            "day",
            "job",
            "action_type",
            "recipient_class",
            "metric",
            name="uq_ai_job_metrics_daily_key",
        ),
    )
    op.create_index(
        "ix_ai_job_metrics_daily_job_day",
        "ai_job_metrics_daily",
        ["tenant_id", "job", "day"],
        unique=False,
    )
    op.create_index(
        op.f("ix_ai_job_metrics_daily_tenant_id"),
        "ai_job_metrics_daily",
        ["tenant_id"],
        unique=False,
    )

    # ------------------------------------------------------------ RLS, partitions, retention
    for table in ("shadow_runs", "shadow_matches", "ai_job_metrics_daily"):
        for stmt in tenant_rls_sql(table):
            op.execute(stmt)
    op.execute("CREATE TABLE shadow_runs_default PARTITION OF shadow_runs DEFAULT")
    for stmt in _partition_rls("shadow_runs_default"):
        op.execute(stmt)
    op.execute(ENSURE_PARTITIONS)
    op.execute("REVOKE ALL ON FUNCTION ensure_shadow_partitions(date, integer) FROM PUBLIC")
    op.execute(f"GRANT EXECUTE ON FUNCTION ensure_shadow_partitions(date, integer) TO {APP_ROLE}")
    op.execute(f"SELECT ensure_shadow_partitions(DATE '{FIRST_PARTITION}', {INITIAL_MONTHS})")

    op.execute(f"GRANT SELECT, DELETE ON shadow_runs, shadow_matches TO {SCHEDULER_ROLE}")
    op.execute(PURGE_SHADOW_RUNS)
    op.execute(f"GRANT CREATE ON SCHEMA public TO {SCHEDULER_ROLE}")
    op.execute(f"ALTER FUNCTION purge_shadow_runs(timestamptz, integer) OWNER TO {SCHEDULER_ROLE}")
    op.execute(f"REVOKE CREATE ON SCHEMA public FROM {SCHEDULER_ROLE}")
    op.execute("REVOKE ALL ON FUNCTION purge_shadow_runs(timestamptz, integer) FROM PUBLIC")
    op.execute(f"GRANT EXECUTE ON FUNCTION purge_shadow_runs(timestamptz, integer) TO {APP_ROLE}")


def downgrade() -> None:
    op.execute("DROP FUNCTION IF EXISTS purge_shadow_runs(timestamptz, integer)")
    op.execute("DROP FUNCTION IF EXISTS ensure_shadow_partitions(date, integer)")
    op.drop_table("ai_job_metrics_daily")
    op.drop_table("shadow_matches")
    op.execute("DROP TABLE IF EXISTS shadow_runs CASCADE")

    # Shadow readings are bookkeeping for shadow runs: they go with them.
    _unforced("extraction_runs", "DELETE FROM extraction_runs WHERE trigger = 'shadow'")
    for (table, column), ours in ADDED.items():
        _set_check(table, column, [v for v in _live_values(table, column) if v not in ours])

    op.drop_constraint("ck_ai_feature_settings_mode_matches_enabled", "ai_feature_settings")
    op.drop_constraint("ck_ai_feature_settings_mode_valid", "ai_feature_settings")
    op.drop_column("ai_feature_settings", "mode")

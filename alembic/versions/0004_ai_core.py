"""ai core: ai_runs + llm_calls (tenant RLS, monthly range partitions)

Revision ID: 0004
Revises: 0003
Create Date: 2026-12-01

ADR 0006 (monthly partitions for large append-only tables) and ADR 0015. Partitions are created by
`ensure_ai_log_partitions(from, months)`, a SECURITY DEFINER function owned by the migration role
and executable by the app role, so a scheduled task can add next months' partitions without the
app role owning or creating arbitrary tables. A DEFAULT partition catches anything outside the
created range, so inserts never fail.
"""

from __future__ import annotations

from collections.abc import Sequence

from alembic import op

from app.db.rls import APP_ROLE, TENANT_PREDICATE, tenant_rls_sql

revision: str = "0004"
down_revision: str | None = "0003"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

# Frozen copies of the StrEnums in app/core/constants.py at the time of this migration.
RUN_STATUSES = ("running", "succeeded", "needs_review", "deferred", "failed")
CALL_STATUSES = ("ok", "invalid_output", "unavailable", "rejected", "refused")
CALL_PURPOSES = ("primary", "validation_retry", "fallback", "second_opinion", "chat")

FIRST_PARTITION = "2026-11-01"
INITIAL_MONTHS = 15


def _in(values: Sequence[str]) -> str:
    return ", ".join(f"'{v}'" for v in values)


TOKENS_AND_COST = """
  input_tokens integer NOT NULL DEFAULT 0,
  cached_input_tokens integer NOT NULL DEFAULT 0,
  cache_write_tokens integer NOT NULL DEFAULT 0,
  output_tokens integer NOT NULL DEFAULT 0,
  cost_usd numeric(18, 8) NOT NULL DEFAULT 0,
  latency_ms integer NOT NULL DEFAULT 0,
"""

AI_RUNS = f"""
CREATE TABLE ai_runs (
  id uuid NOT NULL,
  created_at timestamptz NOT NULL,
  tenant_id uuid NOT NULL,
  updated_at timestamptz NOT NULL DEFAULT now(),
  finished_at timestamptz,
  workflow varchar(100) NOT NULL,
  node varchar(100) NOT NULL,
  task varchar(100) NOT NULL,
  tier varchar(20) NOT NULL,
  status varchar(20) NOT NULL DEFAULT 'running',
  reason varchar(100),
  model varchar(100),
  provider varchar(50),
  prompt_id varchar(100) NOT NULL,
  prompt_version varchar(50) NOT NULL,
  prompt_hash varchar(64) NOT NULL,
  input_refs jsonb NOT NULL DEFAULT '{{}}'::jsonb,
  output jsonb,
  {TOKENS_AND_COST}
  attempts integer NOT NULL DEFAULT 0,
  error text,
  trace_id varchar(64) NOT NULL,
  shipment_id uuid,
  CONSTRAINT pk_ai_runs PRIMARY KEY (id, created_at),
  CONSTRAINT ck_ai_runs_status CHECK (status IN ({_in(RUN_STATUSES)})),
  CONSTRAINT ck_ai_runs_tokens CHECK (
    input_tokens >= 0 AND cached_input_tokens >= 0 AND cache_write_tokens >= 0
    AND output_tokens >= 0 AND cost_usd >= 0
  )
) PARTITION BY RANGE (created_at)
"""

LLM_CALLS = f"""
CREATE TABLE llm_calls (
  id uuid NOT NULL,
  created_at timestamptz NOT NULL,
  tenant_id uuid NOT NULL,
  ai_run_id uuid NOT NULL,
  task varchar(100) NOT NULL,
  attempt integer NOT NULL,
  purpose varchar(20) NOT NULL,
  status varchar(20) NOT NULL,
  model varchar(100) NOT NULL,
  provider varchar(50) NOT NULL,
  prompt_id varchar(100) NOT NULL,
  prompt_version varchar(50) NOT NULL,
  {TOKENS_AND_COST}
  provider_request_id varchar(200),
  error text,
  trace_id varchar(64) NOT NULL,
  CONSTRAINT pk_llm_calls PRIMARY KEY (id, created_at),
  CONSTRAINT ck_llm_calls_status CHECK (status IN ({_in(CALL_STATUSES)})),
  CONSTRAINT ck_llm_calls_purpose CHECK (purpose IN ({_in(CALL_PURPOSES)})),
  CONSTRAINT ck_llm_calls_tokens CHECK (
    input_tokens >= 0 AND cached_input_tokens >= 0 AND cache_write_tokens >= 0
    AND output_tokens >= 0 AND cost_usd >= 0
  )
) PARTITION BY RANGE (created_at)
"""

_PREDICATE_LITERAL = "'" + TENANT_PREDICATE.replace("'", "''") + "'"

# Policies on partitions too: the app role has no grants on partitions (only on the parents, whose
# policy applies to every query through them), and forced RLS on each partition keeps even the
# owner from reading rows by addressing a partition directly.
ENSURE_PARTITIONS = f"""
CREATE FUNCTION ensure_ai_log_partitions(p_from date, p_months integer)
RETURNS integer
LANGUAGE plpgsql
SECURITY DEFINER
SET search_path = public, pg_temp
AS $fn$
DECLARE
  parent text;
  month_start date;
  part text;
  created integer := 0;
BEGIN
  IF p_months < 1 OR p_months > 24 THEN
    RAISE EXCEPTION 'p_months must be between 1 and 24, got %', p_months;
  END IF;
  FOREACH parent IN ARRAY ARRAY['ai_runs', 'llm_calls'] LOOP
    FOR i IN 0 .. p_months - 1 LOOP
      month_start := (date_trunc('month', p_from) + make_interval(months => i))::date;
      part := format('%s_p%s', parent, to_char(month_start, 'YYYYMM'));
      IF to_regclass(part) IS NULL THEN
        EXECUTE format(
          'CREATE TABLE %I PARTITION OF %I FOR VALUES FROM (%L) TO (%L)',
          part, parent,
          to_char(month_start, 'YYYY-MM-DD') || ' 00:00:00+00',
          to_char((month_start + interval '1 month')::date, 'YYYY-MM-DD') || ' 00:00:00+00'
        );
        EXECUTE format('ALTER TABLE %I ENABLE ROW LEVEL SECURITY', part);
        EXECUTE format('ALTER TABLE %I FORCE ROW LEVEL SECURITY', part);
        EXECUTE format(
          'CREATE POLICY tenant_isolation ON %I USING (%s) WITH CHECK (%s)',
          part, {_PREDICATE_LITERAL}, {_PREDICATE_LITERAL}
        );
        created := created + 1;
      END IF;
    END LOOP;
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


def upgrade() -> None:
    op.execute(AI_RUNS)
    op.execute("CREATE INDEX ix_ai_runs_tenant_id ON ai_runs (tenant_id)")
    op.execute("CREATE INDEX ix_ai_runs_task_created_at ON ai_runs (task, created_at)")
    op.execute(LLM_CALLS)
    op.execute("CREATE INDEX ix_llm_calls_tenant_id ON llm_calls (tenant_id)")
    op.execute("CREATE INDEX ix_llm_calls_ai_run_id ON llm_calls (ai_run_id)")
    for table in ("ai_runs", "llm_calls"):
        for stmt in tenant_rls_sql(table):
            op.execute(stmt)
        op.execute(f"CREATE TABLE {table}_default PARTITION OF {table} DEFAULT")
        for stmt in _partition_rls(f"{table}_default"):
            op.execute(stmt)

    op.execute(ENSURE_PARTITIONS)
    op.execute("REVOKE ALL ON FUNCTION ensure_ai_log_partitions(date, integer) FROM PUBLIC")
    op.execute(f"GRANT EXECUTE ON FUNCTION ensure_ai_log_partitions(date, integer) TO {APP_ROLE}")
    op.execute(f"SELECT ensure_ai_log_partitions(DATE '{FIRST_PARTITION}', {INITIAL_MONTHS})")


def downgrade() -> None:
    op.execute("DROP FUNCTION IF EXISTS ensure_ai_log_partitions(date, integer)")
    op.execute("DROP TABLE IF EXISTS llm_calls CASCADE")
    op.execute("DROP TABLE IF EXISTS ai_runs CASCADE")

"""glue: cross-module foreign keys, outbound sent keys, shipment required documents, feedback for
document fields, timer attempts/parking, maintenance functions

Revision ID: 0020
Revises: 0015
Create Date: 2026-12-01

Written by hand (ADR 0040, 0041, 0042).

Foreign keys between modules are added `NOT VALID` and then validated only when no existing row
points at a missing record. Rows that do (data written while the links were plain UUIDs) are
kept as they are (never deleted or nulled: they are history); the constraint still checks every
new or changed reference. RLS is FORCEd on the tenant tables, which hides rows even from the
owner, so the orphan checks and backfills run with FORCE switched off inside this migration's
transaction and switched back on before it commits.
"""

from __future__ import annotations

import importlib.util
from collections.abc import Sequence
from pathlib import Path
from types import ModuleType

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

from app.db.rls import APP_ROLE, SCHEDULER_ROLE, TENANT_PREDICATE, tenant_rls_sql

revision: str = "0020"
down_revision: str | None = "0015"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

# Frozen copies of the StrEnums at the time of this migration.
TIMER_STATUSES = ("pending", "fired", "cancelled", "parked")
OLD_TIMER_STATUSES = ("pending", "fired", "cancelled")
FEEDBACK_KINDS = (
    "approve_as_is",
    "edit",
    "reject",
    "thumbs_up",
    "thumbs_down",
    "field_confirmed",
    "field_corrected",
)
OLD_FEEDBACK_KINDS = ("approve_as_is", "edit", "reject", "thumbs_up", "thumbs_down")
SEND_STATUSES = ("sending", "sent", "failed", "unconfirmed")
CHANNELS = ("email", "whatsapp", "phone", "portal")
REQ_STATUSES = ("missing", "received", "in_review", "approved", "waived")
REQ_LEVELS = ("mandatory", "conditional")
REQ_STAGES = ("planning", "booking", "docs", "customs", "at_sea", "arrived", "payment")
PROVIDERS = (
    "us",
    "supplier",
    "buyer",
    "forwarder",
    "carrier",
    "broker",
    "authority",
    "inspection_agency",
    "insurer",
    "bank",
)

NEW_TENANT_TABLES = ("outbound_sends", "shipment_doc_requirements")

# (table, column, referenced table, referenced column, on delete)
FOREIGN_KEYS: tuple[tuple[str, str, str, str, str], ...] = (
    ("documents", "shipment_id", "shipments", "id", "RESTRICT"),
    ("documents", "sales_order_id", "sales_orders", "id", "RESTRICT"),
    ("documents", "purchase_order_id", "purchase_orders", "id", "RESTRICT"),
    ("documents", "received_via_message_id", "message_keys", "message_id", "SET NULL"),
    ("shipments", "sales_order_id", "sales_orders", "id", "RESTRICT"),
    ("shipments", "lc_id", "letters_of_credit", "id", "RESTRICT"),
    ("shipment_lines", "sales_order_line_id", "sales_order_lines", "id", "SET NULL"),
    ("letters_of_credit", "shipment_id", "shipments", "id", "RESTRICT"),
    ("letters_of_credit", "sales_order_id", "sales_orders", "id", "RESTRICT"),
    ("check_runs", "shipment_id", "shipments", "id", "RESTRICT"),
    ("discrepancies", "shipment_id", "shipments", "id", "RESTRICT"),
    ("discrepancies", "subject_document_id", "documents", "id", "SET NULL"),
    ("message_threads", "party_id", "parties", "id", "SET NULL"),
    ("message_threads", "shipment_id", "shipments", "id", "SET NULL"),
    ("message_threads", "order_id", "sales_orders", "id", "SET NULL"),
    ("message_threads", "connection_id", "integration_connections", "id", "SET NULL"),
    ("message_attachments", "document_id", "documents", "id", "SET NULL"),
    ("requirements", "source_message_id", "message_keys", "message_id", "SET NULL"),
    ("approvals", "subject_shipment_id", "shipments", "id", "RESTRICT"),
    ("approvals", "subject_document_id", "documents", "id", "RESTRICT"),
    ("approvals", "subject_discrepancy_id", "discrepancies", "id", "RESTRICT"),
    ("approvals", "subject_quotation_id", "quotations", "id", "RESTRICT"),
    ("approvals", "subject_sales_order_id", "sales_orders", "id", "RESTRICT"),
    ("approvals", "subject_purchase_order_id", "purchase_orders", "id", "RESTRICT"),
    ("feedback", "field_correction_id", "field_corrections", "id", "SET NULL"),
)

TYPED_SUBJECTS = (
    ("subject_shipment_id", "shipment"),
    ("subject_document_id", "document"),
    ("subject_discrepancy_id", "discrepancy"),
    ("subject_quotation_id", "quotation"),
    ("subject_sales_order_id", "sales_order"),
    ("subject_purchase_order_id", "purchase_order"),
)

# Tenant tables read or written across tenants by this migration (orphan checks, backfills).
UNFORCED = tuple(
    sorted({name for t, _, ref, _, _ in FOREIGN_KEYS for name in (t, ref)} | {"field_corrections"})
)

_PREDICATE_LITERAL = "'" + TENANT_PREDICATE.replace("'", "''") + "'"


def _load(filename: str) -> ModuleType:
    """An earlier revision module (to restore the functions it created)."""
    path = Path(__file__).with_name(filename)
    spec = importlib.util.spec_from_file_location(f"_rev_{path.stem}", path)
    assert spec is not None
    assert spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _in(values: Sequence[str]) -> str:
    return ", ".join(f"'{v}'" for v in values)


def _fk_name(table: str, column: str, ref: str) -> str:
    return f"fk_{table}_{column}_{ref}"


# ---------------------------------------------------------------- maintenance functions (ADR 0042)


# Monthly partitions for every partitioned table (ADR 0006 §7, 0009 §7, 0042). Rows of a month
# already in the DEFAULT partition can't move into a new partition without rewriting it, so such
# months are skipped and stay in DEFAULT; the maintenance task creates months ahead, which are
# empty. The skip is the `check_violation` Postgres raises when the DEFAULT partition holds rows of
# the new range (an EXISTS check can't see them: FORCE RLS hides rows from the owner too).
def _ensure_partitions_sql(name: str, parents: Sequence[str], *, replace: bool) -> str:
    parents_sql = ", ".join(f"'{p}'" for p in parents)
    create = "CREATE OR REPLACE FUNCTION" if replace else "CREATE FUNCTION"
    return f"""
{create} {name}(p_from date, p_months integer)
RETURNS integer
LANGUAGE plpgsql
SECURITY DEFINER
SET search_path = public, pg_temp
AS $fn$
DECLARE
  parent text;
  month_start date;
  month_end date;
  part text;
  created integer := 0;
BEGIN
  IF p_months < 1 OR p_months > 24 THEN
    RAISE EXCEPTION 'p_months must be between 1 and 24, got %', p_months;
  END IF;
  FOREACH parent IN ARRAY ARRAY[{parents_sql}] LOOP
    FOR i IN 0 .. p_months - 1 LOOP
      month_start := (date_trunc('month', p_from) + make_interval(months => i))::date;
      month_end := (month_start + interval '1 month')::date;
      part := format('%s_p%s', parent, to_char(month_start, 'YYYYMM'));
      IF to_regclass(part) IS NULL THEN
        BEGIN
          EXECUTE format(
            'CREATE TABLE %I PARTITION OF %I FOR VALUES FROM (%L) TO (%L)',
            part, parent,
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
  END LOOP;
  RETURN created;
END
$fn$
"""


ENSURE_LOG_PARTITIONS = _ensure_partitions_sql(
    "ensure_log_partitions", ("audit_log", "domain_events"), replace=False
)
# The AI-log and message functions (migrations 0004, 0015) failed outright on such a month.
REPLACED_PARTITION_FUNCTIONS = {
    "ensure_ai_log_partitions": ("ai_runs", "llm_calls"),
    "ensure_message_partitions": ("messages",),
}


# Owned by the scheduler role (BYPASSRLS): the app role can't delete across tenants and has no
# DELETE on webhook_events at all. Each returns a count only, never row contents (ADR 0009 §6).
PURGE_IDEMPOTENCY = """
CREATE FUNCTION purge_expired_idempotency_keys(p_at timestamptz, p_max integer)
RETURNS integer LANGUAGE plpgsql SECURITY DEFINER
SET search_path = public, pg_temp AS $fn$
DECLARE
  n integer;
BEGIN
  DELETE FROM idempotency_keys WHERE id IN (
    SELECT id FROM idempotency_keys WHERE expires_at <= p_at LIMIT greatest(p_max, 0)
  );
  GET DIAGNOSTICS n = ROW_COUNT;
  RETURN n;
END
$fn$
"""

PURGE_WEBHOOKS = """
CREATE FUNCTION purge_webhook_events(p_before timestamptz, p_max integer)
RETURNS integer LANGUAGE plpgsql SECURITY DEFINER
SET search_path = public, pg_temp AS $fn$
DECLARE
  n integer;
BEGIN
  DELETE FROM webhook_events WHERE id IN (
    SELECT id FROM webhook_events WHERE received_at < p_before LIMIT greatest(p_max, 0)
  );
  GET DIAGNOSTICS n = ROW_COUNT;
  RETURN n;
END
$fn$
"""

# A UUIDv7 from a row's own creation time, for backfilled rows (ADR 0006 §4).
_UUID7 = """
encode(
  set_byte(
    set_byte(
      overlay(uuid_send(gen_random_uuid())
              placing substring(int8send(floor(extract(epoch FROM {ts}) * 1000)::bigint) FROM 3)
              FROM 1 FOR 6),
      6, (get_byte(uuid_send(gen_random_uuid()), 6) & 15) | 112),
    8, (get_byte(uuid_send(gen_random_uuid()), 8) & 63) | 128),
  'hex')::uuid
"""

FEEDBACK_BACKFILL = f"""
INSERT INTO feedback (
  id, tenant_id, created_at, updated_at, subject_type, subject_id, kind, diff, reason, user_id,
  automation, action_type, ai_run_id, field_correction_id
)
SELECT
  {_UUID7.format(ts="fc.created_at")},
  fc.tenant_id, fc.created_at, fc.created_at, 'document_field', fc.document_field_id,
  CASE fc.kind WHEN 'confirm' THEN 'field_confirmed' ELSE 'field_corrected' END,
  jsonb_strip_nulls(jsonb_build_object(
    'document_id', fc.document_id,
    'field_key', fc.field_key,
    'row_index', fc.row_index,
    'previous_status', fc.previous_status,
    'confidence', fc.confidence,
    'model', fc.model,
    'prompt_version', fc.prompt_version,
    'sensitive', CASE WHEN cf.is_sensitive THEN true END
  )) || CASE WHEN cf.is_sensitive THEN '{{}}'::jsonb ELSE jsonb_strip_nulls(jsonb_build_object(
    'previous_value', fc.previous_value,
    'new_value', fc.new_value,
    'previous_normalized', fc.previous_normalized,
    'new_normalized', fc.new_normalized
  )) END,
  fc.reason, fc.actor_id, 'document_reading', NULL, fc.ai_run_id, fc.id
FROM field_corrections fc
LEFT JOIN canonical_fields cf ON cf.key = fc.field_key
WHERE NOT EXISTS (SELECT 1 FROM feedback f WHERE f.field_correction_id = fc.id)
"""

DISCREPANCY_BACKFILL = """
UPDATE discrepancies d SET subject_document_id = s.document_id
FROM (
  SELECT d2.id, (
    SELECT (e->>'document_id')::uuid FROM jsonb_array_elements(d2.sources) e
    WHERE e->>'role' = 'subject' AND e->>'document_id' IS NOT NULL LIMIT 1
  ) AS document_id
  FROM discrepancies d2
) s
WHERE d.id = s.id AND s.document_id IS NOT NULL
  AND EXISTS (SELECT 1 FROM documents doc WHERE doc.id = s.document_id)
"""


def _add_fk(table: str, column: str, ref: str, ref_column: str, ondelete: str) -> None:
    name = _fk_name(table, column, ref)
    op.execute(
        f"ALTER TABLE {table} ADD CONSTRAINT {name} FOREIGN KEY ({column}) "
        f"REFERENCES {ref} ({ref_column}) ON DELETE {ondelete} NOT VALID"
    )
    op.execute(
        f"""
        DO $$
        BEGIN
          IF EXISTS (
            SELECT 1 FROM {table} c
            WHERE c.{column} IS NOT NULL
              AND NOT EXISTS (SELECT 1 FROM {ref} r WHERE r.{ref_column} = c.{column})
          ) THEN
            RAISE NOTICE '{name}: existing rows point at missing records; kept NOT VALID';
          ELSE
            ALTER TABLE {table} VALIDATE CONSTRAINT {name};
          END IF;
        END $$
        """
    )


def _timestamps() -> list[sa.Column[object]]:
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
    for table in UNFORCED:
        op.execute(f"ALTER TABLE {table} NO FORCE ROW LEVEL SECURITY")

    # ------------------------------------------------------------ timers: attempts + parking
    op.add_column("timers", sa.Column("attempts", sa.Integer(), server_default="0", nullable=False))
    op.add_column("timers", sa.Column("last_error", sa.String(length=500), nullable=True))
    op.create_check_constraint(op.f("ck_timers_attempts_not_negative"), "timers", "attempts >= 0")
    op.drop_constraint(op.f("ck_timers_status_valid"), "timers", type_="check")
    op.create_check_constraint(
        op.f("ck_timers_status_valid"), "timers", f"status IN ({_in(TIMER_STATUSES)})"
    )

    # ------------------------------------------------------------ outbound sent keys (ADR 0040)
    op.create_table(
        "outbound_sends",
        *_timestamps(),
        sa.Column("idempotency_key", sa.String(length=200), nullable=False),
        sa.Column("channel", sa.String(length=16), nullable=False),
        sa.Column("status", sa.String(length=16), nullable=False),
        sa.Column("connection_id", sa.Uuid(), nullable=True),
        sa.Column("provider", sa.String(length=16), nullable=True),
        sa.Column("provider_message_id", sa.String(length=255), nullable=True),
        sa.Column("attempts", sa.Integer(), nullable=False),
        sa.Column("started_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("sent_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("last_error", sa.String(length=500), nullable=True),
        sa.CheckConstraint(
            f"status IN ({_in(SEND_STATUSES)})", name=op.f("ck_outbound_sends_status_valid")
        ),
        sa.CheckConstraint(
            f"channel IN ({_in(CHANNELS)})", name=op.f("ck_outbound_sends_channel_valid")
        ),
        sa.CheckConstraint("attempts >= 1", name=op.f("ck_outbound_sends_attempts_positive")),
        sa.CheckConstraint(
            "status <> 'sent' OR sent_at IS NOT NULL", name=op.f("ck_outbound_sends_sent_has_time")
        ),
        sa.ForeignKeyConstraint(
            ["connection_id"],
            ["integration_connections.id"],
            name=op.f("fk_outbound_sends_connection_id_integration_connections"),
            ondelete="SET NULL",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_outbound_sends")),
        sa.UniqueConstraint(
            "tenant_id", "idempotency_key", name=op.f("uq_outbound_sends_tenant_id")
        ),
    )
    op.create_index(op.f("ix_outbound_sends_tenant_id"), "outbound_sends", ["tenant_id"])

    # ------------------------------------------------------------ required documents (ADR 0041)
    op.create_table(
        "shipment_doc_requirements",
        *_timestamps(),
        sa.Column("shipment_id", sa.Uuid(), nullable=False),
        sa.Column("document_type_code", sa.String(length=32), nullable=False),
        sa.Column("name", sa.String(length=200), nullable=False),
        sa.Column("provider", sa.String(length=24), nullable=False),
        sa.Column("needed_by_stage", sa.String(length=16), nullable=False),
        sa.Column("level", sa.String(length=16), nullable=False),
        sa.Column("lead_time_days", sa.Integer(), nullable=True),
        sa.Column("reasons", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column("notes", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column("sources", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column("depends_on", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column("rules_source", sa.String(length=16), nullable=False),
        sa.Column("is_required", sa.Boolean(), nullable=False),
        sa.Column("status", sa.String(length=16), nullable=False),
        sa.Column("current_document_id", sa.Uuid(), nullable=True),
        sa.Column("waived_reason", sa.Text(), nullable=True),
        sa.Column("waived_by", sa.Uuid(), nullable=True),
        sa.Column("waived_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("computed_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint(
            f"status IN ({_in(REQ_STATUSES)})",
            name=op.f("ck_shipment_doc_requirements_status_valid"),
        ),
        sa.CheckConstraint(
            f"level IN ({_in(REQ_LEVELS)})", name=op.f("ck_shipment_doc_requirements_level_valid")
        ),
        sa.CheckConstraint(
            f"needed_by_stage IN ({_in(REQ_STAGES)})",
            name=op.f("ck_shipment_doc_requirements_needed_by_stage_valid"),
        ),
        sa.CheckConstraint(
            f"provider IN ({_in(PROVIDERS)})",
            name=op.f("ck_shipment_doc_requirements_provider_valid"),
        ),
        sa.CheckConstraint(
            "rules_source IN ('tenant', 'starter')",
            name=op.f("ck_shipment_doc_requirements_rules_source_valid"),
        ),
        sa.CheckConstraint(
            "(status = 'waived') = (waived_reason IS NOT NULL)",
            name=op.f("ck_shipment_doc_requirements_waived_has_reason"),
        ),
        sa.ForeignKeyConstraint(
            ["shipment_id"],
            ["shipments.id"],
            name=op.f("fk_shipment_doc_requirements_shipment_id_shipments"),
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["current_document_id"],
            ["documents.id"],
            name=op.f("fk_shipment_doc_requirements_current_document_id_documents"),
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["waived_by"],
            ["users.id"],
            name=op.f("fk_shipment_doc_requirements_waived_by_users"),
            ondelete="RESTRICT",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_shipment_doc_requirements")),
        sa.UniqueConstraint(
            "tenant_id",
            "shipment_id",
            "document_type_code",
            name=op.f("uq_shipment_doc_requirements_tenant_id"),
        ),
    )
    op.create_index(
        op.f("ix_shipment_doc_requirements_tenant_id"), "shipment_doc_requirements", ["tenant_id"]
    )
    op.create_index(
        op.f("ix_shipment_doc_requirements_shipment"),
        "shipment_doc_requirements",
        ["shipment_id", "is_required"],
    )
    for table in NEW_TENANT_TABLES:
        for stmt in tenant_rls_sql(table):
            op.execute(stmt)

    # ------------------------------------------------------------ new link columns
    op.add_column("discrepancies", sa.Column("subject_document_id", sa.Uuid(), nullable=True))
    op.create_index(
        op.f("ix_discrepancies_subject_document_id"), "discrepancies", ["subject_document_id"]
    )
    op.execute(DISCREPANCY_BACKFILL)

    for column, subject_type in TYPED_SUBJECTS:
        op.execute(
            f"ALTER TABLE approvals ADD COLUMN {column} uuid GENERATED ALWAYS AS "
            f"(CASE WHEN subject_type = '{subject_type}' THEN subject_id END) STORED"
        )

    op.create_unique_constraint(op.f("uq_message_keys_message_id"), "message_keys", ["message_id"])

    # ------------------------------------------------------------ feedback (ADR 0042)
    op.add_column("feedback", sa.Column("field_correction_id", sa.Uuid(), nullable=True))
    op.create_unique_constraint(
        op.f("uq_feedback_field_correction_id"), "feedback", ["field_correction_id"]
    )
    op.drop_constraint(op.f("ck_feedback_kind_valid"), "feedback", type_="check")
    op.create_check_constraint(
        op.f("ck_feedback_kind_valid"), "feedback", f"kind IN ({_in(FEEDBACK_KINDS)})"
    )
    op.execute(FEEDBACK_BACKFILL)

    # ------------------------------------------------------------ foreign keys (ADR 0040)
    for table, column, ref, ref_column, ondelete in FOREIGN_KEYS:
        _add_fk(table, column, ref, ref_column, ondelete)

    for table in UNFORCED:
        op.execute(f"ALTER TABLE {table} FORCE ROW LEVEL SECURITY")

    # ------------------------------------------------------------ maintenance (ADR 0042)
    op.execute(ENSURE_LOG_PARTITIONS)
    for fn, parents in REPLACED_PARTITION_FUNCTIONS.items():
        op.execute(_ensure_partitions_sql(fn, parents, replace=True))
    op.execute("REVOKE ALL ON FUNCTION ensure_log_partitions(date, integer) FROM PUBLIC")
    op.execute(f"GRANT EXECUTE ON FUNCTION ensure_log_partitions(date, integer) TO {APP_ROLE}")

    op.execute(f"GRANT SELECT, DELETE ON idempotency_keys, webhook_events TO {SCHEDULER_ROLE}")
    op.execute(PURGE_IDEMPOTENCY)
    op.execute(PURGE_WEBHOOKS)
    op.execute(f"GRANT CREATE ON SCHEMA public TO {SCHEDULER_ROLE}")
    for fn in ("purge_expired_idempotency_keys", "purge_webhook_events"):
        args = "timestamptz, integer"
        op.execute(f"ALTER FUNCTION {fn}({args}) OWNER TO {SCHEDULER_ROLE}")
        op.execute(f"REVOKE ALL ON FUNCTION {fn}({args}) FROM PUBLIC")
        op.execute(f"GRANT EXECUTE ON FUNCTION {fn}({args}) TO {APP_ROLE}")
    op.execute(f"REVOKE CREATE ON SCHEMA public FROM {SCHEDULER_ROLE}")


def downgrade() -> None:
    op.execute("DROP FUNCTION IF EXISTS purge_webhook_events(timestamptz, integer)")
    op.execute("DROP FUNCTION IF EXISTS purge_expired_idempotency_keys(timestamptz, integer)")
    op.execute(f"REVOKE SELECT, DELETE ON idempotency_keys, webhook_events FROM {SCHEDULER_ROLE}")
    op.execute("DROP FUNCTION IF EXISTS ensure_log_partitions(date, integer)")
    for revision_file in ("0004_ai_core.py", "0015_integrations.py"):
        original = _load(revision_file).ENSURE_PARTITIONS
        op.execute(original.replace("CREATE FUNCTION", "CREATE OR REPLACE FUNCTION", 1))

    for table, column, ref, _, _ in reversed(FOREIGN_KEYS):
        op.execute(f"ALTER TABLE {table} DROP CONSTRAINT IF EXISTS {_fk_name(table, column, ref)}")

    # Owner-run data fixes need FORCE off (it hides rows from the owner too).
    for table in ("feedback", "timers"):
        op.execute(f"ALTER TABLE {table} NO FORCE ROW LEVEL SECURITY")
    op.execute("DELETE FROM feedback WHERE field_correction_id IS NOT NULL")
    op.execute("UPDATE timers SET status = 'pending' WHERE status = 'parked'")
    for table in ("feedback", "timers"):
        op.execute(f"ALTER TABLE {table} FORCE ROW LEVEL SECURITY")
    op.drop_constraint(op.f("ck_feedback_kind_valid"), "feedback", type_="check")
    op.create_check_constraint(
        op.f("ck_feedback_kind_valid"), "feedback", f"kind IN ({_in(OLD_FEEDBACK_KINDS)})"
    )
    op.drop_constraint(op.f("uq_feedback_field_correction_id"), "feedback", type_="unique")
    op.drop_column("feedback", "field_correction_id")

    op.drop_constraint(op.f("uq_message_keys_message_id"), "message_keys", type_="unique")
    for column, _ in TYPED_SUBJECTS:
        op.drop_column("approvals", column)
    op.drop_index(op.f("ix_discrepancies_subject_document_id"), table_name="discrepancies")
    op.drop_column("discrepancies", "subject_document_id")

    op.drop_table("shipment_doc_requirements")
    op.drop_table("outbound_sends")

    op.drop_constraint(op.f("ck_timers_status_valid"), "timers", type_="check")
    op.create_check_constraint(
        op.f("ck_timers_status_valid"), "timers", f"status IN ({_in(OLD_TIMER_STATUSES)})"
    )
    op.drop_constraint(op.f("ck_timers_attempts_not_negative"), "timers", type_="check")
    op.drop_column("timers", "last_error")
    op.drop_column("timers", "attempts")

"""integrations: connections, webhook replay log, inbox threads/messages/attachments, imports

Revision ID: 0015
Revises: 0012
Create Date: 2026-12-01

ADR 0035. `messages` is range-partitioned by month (ADR 0006) with a DEFAULT partition; monthly
partitions come from `ensure_message_partitions(from, months)`, a SECURITY DEFINER function owned by
the migration role and executable by the app role (same pattern as `ensure_ai_log_partitions`,
ADR 0015). Inbound idempotency is enforced by the unique index on `message_keys`.

`webhook_events` is global (no tenant): replay protection runs before the tenant is known. A
webhook finds its tenant through `tenant_for_composio_account(text)`, a SECURITY DEFINER function
owned by the scheduler role that returns a tenant id only (ADR 0009 §6 pattern).
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

from app.db.rls import APP_ROLE, SCHEDULER_ROLE, TENANT_PREDICATE, global_table_sql, tenant_rls_sql

revision: str = "0015"
down_revision: str | None = "0012"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

TENANT_TABLES = (
    "integration_connections",
    "message_threads",
    "messages",
    "message_keys",
    "message_attachments",
    "imports",
    "import_rows",
)
GLOBAL_TABLES = ("webhook_events",)

FIRST_PARTITION = "2026-11-01"
INITIAL_MONTHS = 15

_PREDICATE_LITERAL = "'" + TENANT_PREDICATE.replace("'", "''") + "'"

ENSURE_PARTITIONS = f"""
CREATE FUNCTION ensure_message_partitions(p_from date, p_months integer)
RETURNS integer
LANGUAGE plpgsql
SECURITY DEFINER
SET search_path = public, pg_temp
AS $fn$
DECLARE
  month_start date;
  part text;
  created integer := 0;
BEGIN
  IF p_months < 1 OR p_months > 24 THEN
    RAISE EXCEPTION 'p_months must be between 1 and 24, got %', p_months;
  END IF;
  FOR i IN 0 .. p_months - 1 LOOP
    month_start := (date_trunc('month', p_from) + make_interval(months => i))::date;
    part := format('messages_p%s', to_char(month_start, 'YYYYMM'));
    IF to_regclass(part) IS NULL THEN
      EXECUTE format(
        'CREATE TABLE %I PARTITION OF messages FOR VALUES FROM (%L) TO (%L)',
        part,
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
  RETURN created;
END
$fn$
"""

TENANT_FOR_ACCOUNT = """
CREATE FUNCTION tenant_for_composio_account(p_account text)
RETURNS uuid LANGUAGE sql STABLE SECURITY DEFINER
SET search_path = public, pg_temp AS $$
    SELECT tenant_id FROM integration_connections
    WHERE composio_account_id = p_account AND status <> 'disconnected'
    LIMIT 1
$$
"""


def _partition_rls(table: str) -> list[str]:
    return [
        f"ALTER TABLE {table} ENABLE ROW LEVEL SECURITY",
        f"ALTER TABLE {table} FORCE ROW LEVEL SECURITY",
        f"CREATE POLICY tenant_isolation ON {table} "
        f"USING ({TENANT_PREDICATE}) WITH CHECK ({TENANT_PREDICATE})",
    ]


def upgrade() -> None:
    op.create_table(
        "imports",
        sa.Column("kind", sa.String(length=16), nullable=False),
        sa.Column("status", sa.String(length=24), nullable=False),
        sa.Column("filename", sa.String(length=300), nullable=False),
        sa.Column("file_key", sa.String(length=300), nullable=False),
        sa.Column("file_sha256", sa.String(length=64), nullable=False),
        sa.Column("size_bytes", sa.Integer(), nullable=False),
        sa.Column("row_count", sa.Integer(), nullable=False),
        sa.Column("headers", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column("proposal", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column("mapping", postgresql.JSONB(astext_type=sa.Text()), nullable=True),
        sa.Column("summary", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column("ai_run_id", sa.Uuid(), nullable=True),
        sa.Column("completed_at", sa.DateTime(timezone=True), nullable=True),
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
        sa.CheckConstraint("kind IN ('parties', 'products')", name=op.f("ck_imports_kind_valid")),
        sa.CheckConstraint(
            "status IN ('mapping_proposed', 'completed', 'failed')",
            name=op.f("ck_imports_status_valid"),
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_imports")),
    )
    op.create_index(op.f("ix_imports_tenant_id"), "imports", ["tenant_id"], unique=False)
    op.create_table(
        "integration_connections",
        sa.Column("provider", sa.String(length=16), nullable=False),
        sa.Column("status", sa.String(length=16), nullable=False),
        sa.Column("health", sa.String(length=16), nullable=False),
        sa.Column("composio_account_id", sa.String(length=100), nullable=True),
        sa.Column("composio_trigger_id", sa.String(length=100), nullable=True),
        sa.Column("provider_account_ref", sa.String(length=100), nullable=True),
        sa.Column("account_address", sa.String(length=320), nullable=True),
        sa.Column("scopes", postgresql.ARRAY(sa.String(length=200)), nullable=False),
        sa.Column("connected_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("disconnected_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("last_sync_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("last_event_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("error_count", sa.Integer(), nullable=False),
        sa.Column("last_error", sa.Text(), nullable=True),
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
            "health IN ('unknown', 'ok', 'degraded', 'failing')",
            name=op.f("ck_integration_connections_health_valid"),
        ),
        sa.CheckConstraint(
            "provider IN ('gmail', 'outlook', 'whatsapp')",
            name=op.f("ck_integration_connections_provider_valid"),
        ),
        sa.CheckConstraint(
            "status IN ('pending', 'active', 'error', 'disconnected')",
            name=op.f("ck_integration_connections_status_valid"),
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_integration_connections")),
    )
    op.create_index(
        "ix_integration_connections_provider",
        "integration_connections",
        ["tenant_id", "provider", "status"],
        unique=False,
    )
    op.create_index(
        op.f("ix_integration_connections_tenant_id"),
        "integration_connections",
        ["tenant_id"],
        unique=False,
    )
    op.create_index(
        "uq_integration_connections_composio_account",
        "integration_connections",
        ["composio_account_id"],
        unique=True,
        postgresql_where=sa.text("composio_account_id IS NOT NULL"),
    )
    op.create_table(
        "message_keys",
        sa.Column("provider", sa.String(length=16), nullable=False),
        sa.Column("provider_message_id", sa.String(length=255), nullable=False),
        sa.Column("message_id", sa.Uuid(), nullable=False),
        sa.Column("message_created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("tenant_id", sa.Uuid(), nullable=False),
        sa.CheckConstraint(
            "provider IN ('gmail', 'outlook', 'whatsapp')",
            name=op.f("ck_message_keys_provider_valid"),
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_message_keys")),
        sa.UniqueConstraint(
            "tenant_id", "provider", "provider_message_id", name=op.f("uq_message_keys_tenant_id")
        ),
    )
    op.create_index(op.f("ix_message_keys_tenant_id"), "message_keys", ["tenant_id"], unique=False)
    op.create_table(
        "message_threads",
        sa.Column("channel", sa.String(length=16), nullable=False),
        sa.Column("provider", sa.String(length=16), nullable=False),
        sa.Column("connection_id", sa.Uuid(), nullable=True),
        sa.Column("external_thread_id", sa.String(length=255), nullable=True),
        sa.Column("subject", sa.String(length=500), nullable=True),
        sa.Column("participants", postgresql.ARRAY(sa.String(length=320)), nullable=False),
        sa.Column("party_id", sa.Uuid(), nullable=True),
        sa.Column("shipment_id", sa.Uuid(), nullable=True),
        sa.Column("order_id", sa.Uuid(), nullable=True),
        sa.Column("link_status", sa.String(length=16), nullable=False),
        sa.Column("linked_by", sa.Uuid(), nullable=True),
        sa.Column("linked_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("summary", sa.String(length=500), nullable=True),
        sa.Column("risk_flags", postgresql.ARRAY(sa.String(length=32)), nullable=False),
        sa.Column("risk_details", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column("held", sa.Boolean(), nullable=False),
        sa.Column("hold_reason", sa.String(length=32), nullable=True),
        sa.Column("candidate_refs", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column("message_count", sa.Integer(), nullable=False),
        sa.Column("last_message_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("last_message_preview", sa.String(length=300), nullable=True),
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
            "channel IN ('email', 'whatsapp')", name=op.f("ck_message_threads_channel_valid")
        ),
        sa.CheckConstraint(
            "link_status IN ('linked', 'needs_linking', 'ignored')",
            name=op.f("ck_message_threads_link_status_valid"),
        ),
        sa.CheckConstraint(
            "provider IN ('gmail', 'outlook', 'whatsapp')",
            name=op.f("ck_message_threads_provider_valid"),
        ),
        sa.CheckConstraint(
            "risk_flags <@ ARRAY['lookalike_domain', 'bank_detail_change', 'urgency_pressure', 'risky_attachment']::varchar[]",
            name=op.f("ck_message_threads_risk_flags_valid"),
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_message_threads")),
        sa.UniqueConstraint(
            "tenant_id", "provider", "external_thread_id", name=op.f("uq_message_threads_tenant_id")
        ),
    )
    op.create_index(
        "ix_message_threads_link_status",
        "message_threads",
        ["tenant_id", "link_status"],
        unique=False,
    )
    op.create_index(
        "ix_message_threads_recent",
        "message_threads",
        ["tenant_id", "last_message_at", "id"],
        unique=False,
    )
    op.create_index(
        "ix_message_threads_risk",
        "message_threads",
        ["risk_flags"],
        unique=False,
        postgresql_using="gin",
    )
    op.create_index(
        op.f("ix_message_threads_tenant_id"), "message_threads", ["tenant_id"], unique=False
    )
    op.create_table(
        "webhook_events",
        sa.Column("source", sa.String(length=16), nullable=False),
        sa.Column("event_id", sa.String(length=255), nullable=False),
        sa.Column("event_type", sa.String(length=120), nullable=True),
        sa.Column("status", sa.String(length=16), nullable=False),
        sa.Column("body_sha256", sa.String(length=64), nullable=False),
        sa.Column("received_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("processed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("attempts", sa.Integer(), nullable=False),
        sa.Column("error", sa.String(length=500), nullable=True),
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.CheckConstraint(
            "source IN ('composio', 'clerk')", name=op.f("ck_webhook_events_source_valid")
        ),
        sa.CheckConstraint(
            "status IN ('received', 'enqueued', 'processed', 'ignored', 'failed')",
            name=op.f("ck_webhook_events_status_valid"),
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_webhook_events")),
        sa.UniqueConstraint("source", "event_id", name=op.f("uq_webhook_events_source")),
    )
    op.create_index(
        "ix_webhook_events_received_at", "webhook_events", ["received_at"], unique=False
    )
    op.create_table(
        "import_rows",
        sa.Column("import_id", sa.Uuid(), nullable=False),
        sa.Column("row_number", sa.Integer(), nullable=False),
        sa.Column("cells", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column("status", sa.String(length=16), nullable=False),
        sa.Column("errors", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column("entity_id", sa.Uuid(), nullable=True),
        sa.Column("duplicate_reason", sa.String(length=200), nullable=True),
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
            "status IN ('pending', 'created', 'duplicate', 'error', 'skipped')",
            name=op.f("ck_import_rows_status_valid"),
        ),
        sa.ForeignKeyConstraint(
            ["import_id"],
            ["imports.id"],
            name=op.f("fk_import_rows_import_id_imports"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_import_rows")),
        sa.UniqueConstraint("import_id", "row_number", name=op.f("uq_import_rows_import_id")),
    )
    op.create_index(op.f("ix_import_rows_import_id"), "import_rows", ["import_id"], unique=False)
    op.create_index(op.f("ix_import_rows_tenant_id"), "import_rows", ["tenant_id"], unique=False)
    op.create_table(
        "message_attachments",
        sa.Column("message_id", sa.Uuid(), nullable=False),
        sa.Column("thread_id", sa.Uuid(), nullable=False),
        sa.Column("filename", sa.String(length=300), nullable=False),
        sa.Column("mime_type", sa.String(length=200), nullable=True),
        sa.Column("size_bytes", sa.Integer(), nullable=True),
        sa.Column("sha256", sa.String(length=64), nullable=True),
        sa.Column("storage_key", sa.String(length=300), nullable=True),
        sa.Column("provider_ref", sa.String(length=500), nullable=True),
        sa.Column("document_id", sa.Uuid(), nullable=True),
        sa.Column("risk_reason", sa.String(length=120), nullable=True),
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
        sa.ForeignKeyConstraint(
            ["thread_id"],
            ["message_threads.id"],
            name=op.f("fk_message_attachments_thread_id_message_threads"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_message_attachments")),
    )
    op.create_index(
        "ix_message_attachments_message", "message_attachments", ["message_id"], unique=False
    )
    op.create_index(
        op.f("ix_message_attachments_tenant_id"), "message_attachments", ["tenant_id"], unique=False
    )
    op.create_index(
        op.f("ix_message_attachments_thread_id"), "message_attachments", ["thread_id"], unique=False
    )
    op.create_table(
        "messages",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column("thread_id", sa.Uuid(), nullable=False),
        sa.Column("connection_id", sa.Uuid(), nullable=True),
        sa.Column("channel", sa.String(length=16), nullable=False),
        sa.Column("provider", sa.String(length=16), nullable=False),
        sa.Column("direction", sa.String(length=16), nullable=False),
        sa.Column("provider_message_id", sa.String(length=255), nullable=False),
        sa.Column("from_address", sa.String(length=320), nullable=True),
        sa.Column("from_name", sa.String(length=200), nullable=True),
        sa.Column("to_addresses", postgresql.ARRAY(sa.String(length=320)), nullable=False),
        sa.Column("cc_addresses", postgresql.ARRAY(sa.String(length=320)), nullable=False),
        sa.Column("subject", sa.String(length=500), nullable=True),
        sa.Column("sent_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("preview", sa.String(length=300), nullable=False),
        sa.Column("body_text_key", sa.String(length=300), nullable=True),
        sa.Column("body_html_key", sa.String(length=300), nullable=True),
        sa.Column("body_sha256", sa.String(length=64), nullable=True),
        sa.Column("language", sa.String(length=16), nullable=True),
        sa.Column("is_forwarded", sa.Boolean(), nullable=False),
        sa.Column("forwarded_by", sa.String(length=320), nullable=True),
        sa.Column("original_from", sa.String(length=320), nullable=True),
        sa.Column("headers", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column("risk_flags", postgresql.ARRAY(sa.String(length=32)), nullable=False),
        sa.Column("attachment_count", sa.Integer(), nullable=False),
        sa.Column("tenant_id", sa.Uuid(), nullable=False),
        sa.CheckConstraint(
            "channel IN ('email', 'whatsapp')", name=op.f("ck_messages_channel_valid")
        ),
        sa.CheckConstraint(
            "direction IN ('inbound', 'outbound')", name=op.f("ck_messages_direction_valid")
        ),
        sa.CheckConstraint(
            "provider IN ('gmail', 'outlook', 'whatsapp')", name=op.f("ck_messages_provider_valid")
        ),
        sa.CheckConstraint(
            "risk_flags <@ ARRAY['lookalike_domain', 'bank_detail_change', 'urgency_pressure', 'risky_attachment']::varchar[]",
            name=op.f("ck_messages_risk_flags_valid"),
        ),
        sa.ForeignKeyConstraint(
            ["thread_id"],
            ["message_threads.id"],
            name=op.f("fk_messages_thread_id_message_threads"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", "created_at", name=op.f("pk_messages")),
        postgresql_partition_by="RANGE (created_at)",
    )
    op.create_index("ix_messages_id", "messages", ["id"], unique=False)
    op.create_index(op.f("ix_messages_tenant_id"), "messages", ["tenant_id"], unique=False)
    op.create_index("ix_messages_thread", "messages", ["thread_id", "sent_at"], unique=False)

    for table in TENANT_TABLES:
        for stmt in tenant_rls_sql(table):
            op.execute(stmt)
    for table in GLOBAL_TABLES:
        for stmt in global_table_sql(table):
            op.execute(stmt)

    op.execute("CREATE TABLE messages_default PARTITION OF messages DEFAULT")
    for stmt in _partition_rls("messages_default"):
        op.execute(stmt)
    op.execute(ENSURE_PARTITIONS)
    op.execute("REVOKE ALL ON FUNCTION ensure_message_partitions(date, integer) FROM PUBLIC")
    op.execute(f"GRANT EXECUTE ON FUNCTION ensure_message_partitions(date, integer) TO {APP_ROLE}")
    op.execute(f"SELECT ensure_message_partitions(DATE '{FIRST_PARTITION}', {INITIAL_MONTHS})")

    # Webhooks resolve their tenant from the Composio account without a tenant session. The
    # function returns the tenant id only, never row contents (ADR 0009 §6).
    op.execute(f"GRANT SELECT ON integration_connections TO {SCHEDULER_ROLE}")
    op.execute(TENANT_FOR_ACCOUNT)
    op.execute(f"GRANT CREATE ON SCHEMA public TO {SCHEDULER_ROLE}")
    op.execute(f"ALTER FUNCTION tenant_for_composio_account(text) OWNER TO {SCHEDULER_ROLE}")
    op.execute(f"REVOKE CREATE ON SCHEMA public FROM {SCHEDULER_ROLE}")
    op.execute("REVOKE ALL ON FUNCTION tenant_for_composio_account(text) FROM PUBLIC")
    op.execute(f"GRANT EXECUTE ON FUNCTION tenant_for_composio_account(text) TO {APP_ROLE}")


def downgrade() -> None:
    op.execute("DROP FUNCTION IF EXISTS tenant_for_composio_account(text)")
    op.execute(f"REVOKE ALL ON integration_connections FROM {SCHEDULER_ROLE}")
    op.execute("DROP FUNCTION IF EXISTS ensure_message_partitions(date, integer)")
    for table in (
        "import_rows",
        "imports",
        "message_attachments",
        "message_keys",
        "messages",
        "message_threads",
        "webhook_events",
        "integration_connections",
    ):
        op.execute(f"DROP TABLE IF EXISTS {table} CASCADE")

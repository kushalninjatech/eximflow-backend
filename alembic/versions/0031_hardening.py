"""hardening: tenant data rights, statutory retention, ops metrics functions, list indexes

Revision ID: 0031
Revises: 0026
Create Date: 2026-12-01

ADR 0066-0068.
- `tenant_data_requests` (tenant RLS): workspace export archives and scheduled deletions.
- `documents.retain_until`: statutory documents kept after a workspace is deleted.
- `tenants.status` learns `deleted` (a tombstone without members or data).
- The rule-pack freeze triggers (0014) let a workspace purge delete that workspace's published
  versions, and nothing else: only inside a transaction that set `app.tenant_purge` to the row's
  tenant id (and RLS already limits it to that tenant).
- `ops_outbox_status_counts()` / `ops_timer_lag_seconds()`: counts and a lag for metrics, owned by
  the scheduler role like the due-work functions (no row data leaves them).
- Indexes for list endpoints found by the load test (docs/plans/M12-hardening.md).
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

from app.db.rls import APP_ROLE, SCHEDULER_ROLE, tenant_rls_sql

revision: str = "0031"
down_revision: str | None = "0026"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_PURGING = "current_setting('app.tenant_purge', true) = OLD.tenant_id::text"

VERSION_FROZEN = f"""
CREATE OR REPLACE FUNCTION rule_pack_version_frozen() RETURNS trigger
LANGUAGE plpgsql SET search_path = public, pg_temp AS $fn$
BEGIN
  IF TG_OP = 'DELETE' AND {_PURGING} THEN
    RETURN OLD;  -- workspace deletion (ADR 0068)
  END IF;
  IF OLD.status = 'published' THEN
    RAISE EXCEPTION 'rule pack version % is published and cannot change', OLD.id
      USING ERRCODE = 'check_violation';
  END IF;
  RETURN CASE WHEN TG_OP = 'DELETE' THEN OLD ELSE NEW END;
END
$fn$
"""

CONTENT_FROZEN = f"""
CREATE OR REPLACE FUNCTION rule_pack_content_frozen() RETURNS trigger
LANGUAGE plpgsql SET search_path = public, pg_temp AS $fn$
DECLARE
  version_ids uuid[];
BEGIN
  IF TG_OP = 'DELETE' AND {_PURGING} THEN
    RETURN OLD;  -- workspace deletion (ADR 0068)
  END IF;
  IF TG_OP = 'INSERT' THEN
    version_ids := ARRAY[NEW.rule_pack_version_id];
  ELSIF TG_OP = 'DELETE' THEN
    version_ids := ARRAY[OLD.rule_pack_version_id];
  ELSE
    version_ids := ARRAY[OLD.rule_pack_version_id, NEW.rule_pack_version_id];
  END IF;
  IF EXISTS (
    SELECT 1 FROM rule_pack_versions v
    WHERE v.id = ANY(version_ids) AND v.status = 'published'
  ) THEN
    RAISE EXCEPTION 'rules of a published rule pack version cannot change'
      USING ERRCODE = 'check_violation';
  END IF;
  RETURN CASE WHEN TG_OP = 'DELETE' THEN OLD ELSE NEW END;
END
$fn$
"""

# The 0014 bodies, restored on downgrade.
VERSION_FROZEN_0014 = VERSION_FROZEN.replace(
    f"""  IF TG_OP = 'DELETE' AND {_PURGING} THEN
    RETURN OLD;  -- workspace deletion (ADR 0068)
  END IF;
""",
    "",
)
CONTENT_FROZEN_0014 = CONTENT_FROZEN.replace(
    f"""  IF TG_OP = 'DELETE' AND {_PURGING} THEN
    RETURN OLD;  -- workspace deletion (ADR 0068)
  END IF;
""",
    "",
)

OPS_FUNCTIONS = (
    """
    CREATE FUNCTION ops_outbox_status_counts()
    RETURNS TABLE (status text, items bigint) LANGUAGE sql STABLE SECURITY DEFINER
    SET search_path = public, pg_temp AS $$
        SELECT status::text, count(*) FROM outbox GROUP BY status
    $$
    """,
    """
    CREATE FUNCTION ops_timer_lag_seconds(at timestamptz)
    RETURNS double precision LANGUAGE sql STABLE SECURITY DEFINER
    SET search_path = public, pg_temp AS $$
        SELECT COALESCE(EXTRACT(EPOCH FROM at - min(due_at)), 0)::double precision
        FROM timers WHERE status = 'pending' AND due_at <= at
    $$
    """,
)
OPS_SIGNATURES = ("ops_outbox_status_counts()", "ops_timer_lag_seconds(timestamptz)")

# Load test (docs/plans/M12-hardening.md): foreign keys that reads filter on and that every parent
# delete checks (no index meant a scan of the whole child table per parent row).
LIST_INDEXES: tuple[tuple[str, str, str], ...] = (
    ("ix_message_threads_shipment_id", "message_threads", "shipment_id"),
    ("ix_message_threads_party_id", "message_threads", "party_id"),
    ("ix_message_threads_order_id", "message_threads", "order_id"),
    ("ix_approvals_subject_shipment_id", "approvals", "subject_shipment_id"),
    ("ix_documents_received_via_message_id", "documents", "received_via_message_id"),
    ("ix_message_attachments_document_id", "message_attachments", "document_id"),
    ("ix_tracking_events_container_id", "tracking_events", "container_id"),
)


def upgrade() -> None:
    op.create_table(
        "tenant_data_requests",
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
        sa.Column("kind", sa.String(length=16), nullable=False),
        sa.Column("status", sa.String(length=16), nullable=False),
        sa.Column("requested_by", sa.Uuid(), nullable=True),
        sa.Column("scheduled_for", sa.DateTime(timezone=True), nullable=True),
        sa.Column("started_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("finished_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("storage_key", sa.String(length=300), nullable=True),
        sa.Column("size_bytes", sa.BigInteger(), nullable=True),
        sa.Column("sha256", sa.String(length=64), nullable=True),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("summary", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column("error", sa.String(length=200), nullable=True),
        sa.CheckConstraint(
            "kind IN ('export', 'delete')", name=op.f("ck_tenant_data_requests_kind_valid")
        ),
        sa.CheckConstraint(
            "status IN ('queued', 'scheduled', 'running', 'ready', 'retaining', 'completed', "
            "'cancelled', 'failed', 'expired')",
            name=op.f("ck_tenant_data_requests_status_valid"),
        ),
        sa.CheckConstraint(
            "kind = 'delete' OR scheduled_for IS NULL",
            name=op.f("ck_tenant_data_requests_schedule_only_delete"),
        ),
        sa.CheckConstraint(
            "sha256 IS NULL OR sha256 ~ '^[0-9a-f]{64}$'",
            name=op.f("ck_tenant_data_requests_sha256_format"),
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_tenant_data_requests")),
    )
    op.create_index(
        op.f("ix_tenant_data_requests_tenant_id"), "tenant_data_requests", ["tenant_id"]
    )
    op.create_index(
        "uq_tenant_data_requests_active_export",
        "tenant_data_requests",
        ["tenant_id"],
        unique=True,
        postgresql_where=sa.text("kind = 'export' AND status IN ('queued', 'running')"),
    )
    op.create_index(
        "uq_tenant_data_requests_active_delete",
        "tenant_data_requests",
        ["tenant_id"],
        unique=True,
        postgresql_where=sa.text("kind = 'delete' AND status IN ('scheduled', 'running')"),
    )
    for stmt in tenant_rls_sql("tenant_data_requests"):
        op.execute(stmt)

    op.add_column("documents", sa.Column("retain_until", sa.Date(), nullable=True))

    op.drop_constraint(op.f("ck_tenants_status_valid"), "tenants", type_="check")
    op.create_check_constraint(
        op.f("ck_tenants_status_valid"), "tenants", "status IN ('active', 'suspended', 'deleted')"
    )

    op.execute(VERSION_FROZEN)
    op.execute(CONTENT_FROZEN)

    op.execute(f"GRANT CREATE ON SCHEMA public TO {SCHEDULER_ROLE}")
    for stmt in OPS_FUNCTIONS:
        op.execute(stmt)
    for sig in OPS_SIGNATURES:
        op.execute(f"ALTER FUNCTION {sig} OWNER TO {SCHEDULER_ROLE}")
    op.execute(f"REVOKE CREATE ON SCHEMA public FROM {SCHEDULER_ROLE}")
    for sig in OPS_SIGNATURES:
        op.execute(f"REVOKE ALL ON FUNCTION {sig} FROM PUBLIC")
        op.execute(f"GRANT EXECUTE ON FUNCTION {sig} TO {APP_ROLE}")

    for name, table, column in LIST_INDEXES:
        op.create_index(name, table, [column], postgresql_where=sa.text(f"{column} IS NOT NULL"))


def downgrade() -> None:
    for name, table, _ in reversed(LIST_INDEXES):
        op.drop_index(name, table_name=table)
    for sig in OPS_SIGNATURES:
        op.execute(f"DROP FUNCTION IF EXISTS {sig}")
    op.execute(VERSION_FROZEN_0014)
    op.execute(CONTENT_FROZEN_0014)
    # Tombstones of deleted workspaces would break the old constraint; suspend them instead.
    op.execute("UPDATE tenants SET status = 'suspended' WHERE status = 'deleted'")
    op.drop_constraint(op.f("ck_tenants_status_valid"), "tenants", type_="check")
    op.create_check_constraint(
        op.f("ck_tenants_status_valid"), "tenants", "status IN ('active', 'suspended')"
    )
    op.drop_column("documents", "retain_until")
    op.drop_index("uq_tenant_data_requests_active_delete", table_name="tenant_data_requests")
    op.drop_index("uq_tenant_data_requests_active_export", table_name="tenant_data_requests")
    op.drop_index(op.f("ix_tenant_data_requests_tenant_id"), table_name="tenant_data_requests")
    op.drop_table("tenant_data_requests")

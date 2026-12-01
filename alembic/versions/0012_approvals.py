"""approvals: approvals, autonomy_policies, feedback (tenant RLS); outbox dispatch leases

Revision ID: 0012
Revises: 0014
Create Date: 2026-12-01

ADR 0026 (approvals and autonomy), ADR 0027 (outbox dispatch). Besides the three tenant tables:
- `due_outbox_tenants` also reports items whose dispatch lease expired (a worker died mid-send),
  so they are re-claimed and re-sent under the same idempotency key;
- an index on the outbox recipient contact, used to detect first contact with a recipient.
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

from app.db.rls import tenant_rls_sql

revision: str = "0012"
down_revision: str | None = "0014"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

TENANT_TABLES = ("autonomy_policies", "feedback", "approvals")

DUE_OUTBOX_WITH_LEASES = """
CREATE OR REPLACE FUNCTION due_outbox_tenants(at timestamptz, max_tenants int)
RETURNS SETOF uuid LANGUAGE sql STABLE SECURITY DEFINER
SET search_path = public, pg_temp AS $$
    SELECT DISTINCT tenant_id FROM outbox
    WHERE (
        status = 'pending' AND next_attempt_at <= at
        AND (not_before IS NULL OR not_before <= at)
    ) OR (status = 'dispatching' AND next_attempt_at <= at)
    LIMIT max_tenants
$$
"""

DUE_OUTBOX_ORIGINAL = """
CREATE OR REPLACE FUNCTION due_outbox_tenants(at timestamptz, max_tenants int)
RETURNS SETOF uuid LANGUAGE sql STABLE SECURITY DEFINER
SET search_path = public, pg_temp AS $$
    SELECT DISTINCT tenant_id FROM outbox
    WHERE status = 'pending' AND next_attempt_at <= at
      AND (not_before IS NULL OR not_before <= at)
    LIMIT max_tenants
$$
"""

OUTBOX_RECIPIENT_INDEX = (
    "CREATE INDEX ix_outbox_recipient_contacts ON outbox "
    "USING gin ((payload -> 'recipient' -> 'contact_ids')) WHERE status = 'sent'"
)


def _replace_due_outbox(sql: str) -> None:
    # The function stays owned by the scheduler role; the owner role may replace it as a member.
    op.execute(sql)


def upgrade() -> None:
    op.create_table(
        "autonomy_policies",
        sa.Column("automation", sa.String(length=32), nullable=False),
        sa.Column("action_type", sa.String(length=48), nullable=False),
        sa.Column("recipient_class", sa.String(length=32), nullable=False),
        sa.Column("level", sa.String(length=24), nullable=False),
        sa.Column("conditions", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column("confidence_threshold", sa.Numeric(precision=5, scale=4), nullable=True),
        sa.Column("consecutive_approved_as_is", sa.Integer(), nullable=False),
        sa.Column("approved_as_is_total", sa.Integer(), nullable=False),
        sa.Column("edited_total", sa.Integer(), nullable=False),
        sa.Column("rejected_total", sa.Integer(), nullable=False),
        sa.Column("last_rejection_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("last_decision_at", sa.DateTime(timezone=True), nullable=True),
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
        sa.CheckConstraint(
            "action_type IN ('send_message', 'send_reminder', 'send_document', 'send_buyer_update', 'request_amendment', 'send_payment_reminder', 'submit_shipping_instructions', 'finalize_document', 'select_freight_quote', 'move_money', 'change_bank_details', 'government_filing', 'accept_lc_amendment', 'change_buyer_commitment', 'delete_data')",
            name=op.f("ck_autonomy_policies_action_type_valid"),
        ),
        sa.CheckConstraint(
            "automation IN ('smart_inbox', 'document_reading', 'document_check', 'document_drafting', 'follow_ups', 'freight_quotes', 'live_tracking', 'collections', 'purser')",
            name=op.f("ck_autonomy_policies_automation_valid"),
        ),
        sa.CheckConstraint(
            "level = 'always_ask' OR (action_type NOT IN ('accept_lc_amendment', 'change_bank_details', 'change_buyer_commitment', 'delete_data', 'government_filing', 'move_money') AND recipient_class NOT IN ('government', 'new_recipient'))",
            name=op.f("ck_autonomy_policies_never_automatic"),
        ),
        sa.CheckConstraint(
            "level IN ('always_ask', 'ask_if_unsure', 'act_then_tell')",
            name=op.f("ck_autonomy_policies_level_valid"),
        ),
        sa.CheckConstraint(
            "recipient_class IN ('regular_forwarder', 'customer', 'supplier', 'bank', 'government', 'new_recipient', 'other')",
            name=op.f("ck_autonomy_policies_recipient_class_valid"),
        ),
        sa.CheckConstraint(
            "confidence_threshold IS NULL OR (confidence_threshold >= 0 AND confidence_threshold <= 1)",
            name=op.f("ck_autonomy_policies_threshold_range"),
        ),
        sa.CheckConstraint(
            "consecutive_approved_as_is >= 0 AND approved_as_is_total >= 0 AND edited_total >= 0 AND rejected_total >= 0",
            name=op.f("ck_autonomy_policies_stats_non_negative"),
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_autonomy_policies")),
        sa.UniqueConstraint(
            "tenant_id",
            "automation",
            "action_type",
            "recipient_class",
            name=op.f("uq_autonomy_policies_tenant_id"),
        ),
    )
    op.create_index(
        op.f("ix_autonomy_policies_tenant_id"), "autonomy_policies", ["tenant_id"], unique=False
    )
    op.create_table(
        "feedback",
        sa.Column("subject_type", sa.String(length=64), nullable=False),
        sa.Column("subject_id", sa.Uuid(), nullable=False),
        sa.Column("kind", sa.String(length=24), nullable=False),
        sa.Column("diff", postgresql.JSONB(astext_type=sa.Text()), nullable=True),
        sa.Column("reason", sa.Text(), nullable=True),
        sa.Column("user_id", sa.Uuid(), nullable=True),
        sa.Column("automation", sa.String(length=32), nullable=True),
        sa.Column("action_type", sa.String(length=48), nullable=True),
        sa.Column("ai_run_id", sa.Uuid(), nullable=True),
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
            "kind IN ('approve_as_is', 'edit', 'reject', 'thumbs_up', 'thumbs_down')",
            name=op.f("ck_feedback_kind_valid"),
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_feedback")),
    )
    op.create_index(
        "ix_feedback_automation",
        "feedback",
        ["tenant_id", "automation", "action_type"],
        unique=False,
    )
    op.create_index(
        "ix_feedback_subject", "feedback", ["tenant_id", "subject_type", "subject_id"], unique=False
    )
    op.create_index(op.f("ix_feedback_tenant_id"), "feedback", ["tenant_id"], unique=False)
    op.create_table(
        "approvals",
        sa.Column("automation", sa.String(length=32), nullable=False),
        sa.Column("action_type", sa.String(length=48), nullable=False),
        sa.Column("summary", sa.String(length=300), nullable=False),
        sa.Column("subject_type", sa.String(length=64), nullable=True),
        sa.Column("subject_id", sa.Uuid(), nullable=True),
        sa.Column("channel", sa.String(length=16), nullable=True),
        sa.Column("recipient_party_id", sa.Uuid(), nullable=True),
        sa.Column("recipient_contact_ids", postgresql.ARRAY(sa.Uuid()), nullable=False),
        sa.Column("recipient_class", sa.String(length=32), nullable=True),
        sa.Column("first_contact", sa.Boolean(), nullable=False),
        sa.Column("target_system", sa.String(length=64), nullable=True),
        sa.Column("payload", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column("reasoning", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column("confidence", sa.Numeric(precision=5, scale=4), nullable=True),
        sa.Column("risk_flags", postgresql.ARRAY(sa.String(length=48)), nullable=False),
        sa.Column("scan_findings", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column("inbound_excerpts", postgresql.ARRAY(sa.Text()), nullable=False),
        sa.Column("money_amount", sa.Numeric(precision=18, scale=4), nullable=True),
        sa.Column("money_currency", sa.String(length=3), nullable=True),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("route", sa.String(length=24), nullable=False),
        sa.Column("route_reason", sa.String(length=32), nullable=False),
        sa.Column("status", sa.String(length=24), nullable=False),
        sa.Column("decided_by", sa.Uuid(), nullable=True),
        sa.Column("decided_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("autonomy_policy_id", sa.Uuid(), nullable=True),
        sa.Column("final_payload", postgresql.JSONB(astext_type=sa.Text()), nullable=True),
        sa.Column("edit_diff", postgresql.JSONB(astext_type=sa.Text()), nullable=True),
        sa.Column("reject_reason", sa.Text(), nullable=True),
        sa.Column("ai_run_id", sa.Uuid(), nullable=True),
        sa.Column("outbox_item_id", sa.Uuid(), nullable=True),
        sa.Column("dedupe_key", sa.String(length=200), nullable=True),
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
        sa.Column("version", sa.Integer(), nullable=False),
        sa.CheckConstraint(
            "action_type IN ('send_message', 'send_reminder', 'send_document', 'send_buyer_update', 'request_amendment', 'send_payment_reminder', 'submit_shipping_instructions', 'finalize_document', 'select_freight_quote', 'move_money', 'change_bank_details', 'government_filing', 'accept_lc_amendment', 'change_buyer_commitment', 'delete_data')",
            name=op.f("ck_approvals_action_type_valid"),
        ),
        sa.CheckConstraint(
            "automation IN ('smart_inbox', 'document_reading', 'document_check', 'document_drafting', 'follow_ups', 'freight_quotes', 'live_tracking', 'collections', 'purser')",
            name=op.f("ck_approvals_automation_valid"),
        ),
        sa.CheckConstraint(
            "autonomy_policy_id IS NULL OR (action_type NOT IN ('accept_lc_amendment', 'change_bank_details', 'change_buyer_commitment', 'delete_data', 'government_filing', 'move_money') AND (recipient_class IS NULL OR recipient_class NOT IN ('government', 'new_recipient')) AND NOT first_contact)",
            name=op.f("ck_approvals_auto_only_when_allowed"),
        ),
        sa.CheckConstraint(
            "channel IS NULL OR channel IN ('email', 'whatsapp', 'phone', 'portal')",
            name=op.f("ck_approvals_channel_valid"),
        ),
        sa.CheckConstraint(
            "recipient_class IS NULL OR recipient_class IN ('regular_forwarder', 'customer', 'supplier', 'bank', 'government', 'new_recipient', 'other')",
            name=op.f("ck_approvals_recipient_class_valid"),
        ),
        sa.CheckConstraint(
            "route IN ('require_approval', 'auto_with_undo')", name=op.f("ck_approvals_route_valid")
        ),
        sa.CheckConstraint(
            "route_reason IN ('never_automatic', 'first_contact', 'sensitive_recipient', 'risk_flags', 'no_policy', 'policy_mismatch', 'always_ask', 'low_confidence', 'conditions_not_met', 'policy_allows')",
            name=op.f("ck_approvals_route_reason_valid"),
        ),
        sa.CheckConstraint(
            "status IN ('pending', 'approved', 'edited_and_approved', 'rejected', 'expired', 'cancelled')",
            name=op.f("ck_approvals_status_valid"),
        ),
        sa.CheckConstraint(
            "(money_amount IS NULL) = (money_currency IS NULL)",
            name=op.f("ck_approvals_money_has_currency"),
        ),
        sa.CheckConstraint(
            "confidence IS NULL OR (confidence >= 0 AND confidence <= 1)",
            name=op.f("ck_approvals_confidence_range"),
        ),
        sa.ForeignKeyConstraint(
            ["autonomy_policy_id"],
            ["autonomy_policies.id"],
            name=op.f("fk_approvals_autonomy_policy_id_autonomy_policies"),
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["recipient_party_id"],
            ["parties.id"],
            name=op.f("fk_approvals_recipient_party_id_parties"),
            ondelete="RESTRICT",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_approvals")),
        sa.UniqueConstraint("tenant_id", "dedupe_key", name=op.f("uq_approvals_tenant_id")),
    )
    op.create_index(
        "ix_approvals_automation",
        "approvals",
        ["tenant_id", "automation", "created_at"],
        unique=False,
    )
    op.create_index(
        "ix_approvals_queue", "approvals", ["tenant_id", "status", "created_at"], unique=False
    )
    op.create_index(
        "ix_approvals_subject",
        "approvals",
        ["tenant_id", "subject_type", "subject_id"],
        unique=False,
    )
    op.create_index(op.f("ix_approvals_tenant_id"), "approvals", ["tenant_id"], unique=False)

    for table in TENANT_TABLES:
        for stmt in tenant_rls_sql(table):
            op.execute(stmt)
    op.execute(OUTBOX_RECIPIENT_INDEX)
    _replace_due_outbox(DUE_OUTBOX_WITH_LEASES)


def downgrade() -> None:
    _replace_due_outbox(DUE_OUTBOX_ORIGINAL)
    op.execute("DROP INDEX IF EXISTS ix_outbox_recipient_contacts")
    op.drop_table("approvals")
    op.drop_table("feedback")
    op.drop_table("autonomy_policies")

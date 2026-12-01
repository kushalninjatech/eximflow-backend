"""documents and messages: documents as records, generated-document data, messages from records,
message templates, inbox by hand

Revision ID: 0053
Revises: 0040
Create Date: 2026-12-01

ADRs 0094-0097 (Build 2, C3).

- `documents`: issuer (party or name), `row_version` (metadata ETag), `archived_at`, `locked_at`/
  `locked_by` (finalised), `revision_reason`.
- `generated_documents`: `base_context`, `overrides`, `version`; `DRAFT` (bill of exchange) and
  `BANK_COVER` join the generated types (also on `document_templates`), and `BANK_COVER` joins the
  global `document_types` registry.
- `document_data_overrides` (tenant): who changed which value of a generated document, old -> new.
- `message_templates` and `outbound_messages` (tenant).
- `message_threads`: assignee, read and archived state, `version`.
- `approvals`: automation `manual` and route / route reason `sent_by_person` for a message a person
  sent themselves.

Value lists are frozen here (ADR 0006): later changes come with their own migration.
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

from app.db.rls import tenant_rls_sql

revision: str = "0053"
down_revision: str | None = "0040"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

NEW_TABLES = ("message_templates", "outbound_messages", "document_data_overrides")

_OLD_DOC_TYPES = ("PI", "CI", "PL", "SI", "VGM", "COO", "DGD", "INS", "LC_COVER")
_NEW_DOC_TYPES = (*_OLD_DOC_TYPES, "DRAFT", "BANK_COVER")
_AUTOMATIONS = (
    "smart_inbox",
    "document_reading",
    "document_check",
    "document_drafting",
    "follow_ups",
    "freight_quotes",
    "live_tracking",
    "collections",
    "purser",
)
_ROUTES = ("require_approval", "auto_with_undo")
_ROUTE_REASONS = (
    "never_automatic",
    "first_contact",
    "sensitive_recipient",
    "risk_flags",
    "no_policy",
    "policy_mismatch",
    "always_ask",
    "low_confidence",
    "conditions_not_met",
    "policy_allows",
)

BANK_COVER_TYPE = """
INSERT INTO document_types
  (code, name, category, default_issuer_role, we_generate, directions, expected_fields,
   pack_code, description, sort_order, is_active)
VALUES
  ('BANK_COVER', 'Bank covering letter / collection instruction', 'financial', NULL, true,
   ARRAY['export']::varchar[],
   ARRAY['invoice.number', 'invoice.amount', 'invoice.currency']::varchar[],
   '_global', 'Our letter to our bank with the documents for collection or presentation', 346,
   true)
ON CONFLICT (code) DO NOTHING
"""


def _quoted(values: Sequence[str]) -> str:
    return ", ".join(f"'{v}'" for v in values)


def _check(table: str, name: str, expr: str) -> None:
    op.execute(f"ALTER TABLE {table} DROP CONSTRAINT IF EXISTS {name}")
    op.execute(f"ALTER TABLE {table} ADD CONSTRAINT {name} CHECK ({expr})")


def _doc_type_checks(types: Sequence[str]) -> None:
    for table in ("document_templates", "generated_documents"):
        _check(
            table,
            f"ck_{table}_document_type_code_valid",
            f"document_type_code IN ({_quoted(types)})",
        )


def _approval_checks(*, manual: bool) -> None:
    automations = (*_AUTOMATIONS, "manual") if manual else _AUTOMATIONS
    routes = (*_ROUTES, "sent_by_person") if manual else _ROUTES
    reasons = (*_ROUTE_REASONS, "sent_by_person") if manual else _ROUTE_REASONS
    _check("approvals", "ck_approvals_automation_valid", f"automation IN ({_quoted(automations)})")
    _check("approvals", "ck_approvals_route_valid", f"route IN ({_quoted(routes)})")
    _check("approvals", "ck_approvals_route_reason_valid", f"route_reason IN ({_quoted(reasons)})")


def upgrade() -> None:
    op.create_table(
        "message_templates",
        sa.Column("name", sa.String(length=120), nullable=False),
        sa.Column("purpose", sa.String(length=32), nullable=False),
        sa.Column("channel", sa.String(length=16), nullable=False),
        sa.Column("locale", sa.String(length=8), nullable=False),
        sa.Column("subject_type", sa.String(length=40), nullable=True),
        sa.Column("description", sa.Text(), nullable=True),
        sa.Column("subject_template", sa.String(length=500), nullable=True),
        sa.Column("body_template", sa.Text(), nullable=False),
        sa.Column("whatsapp_template_name", sa.String(length=512), nullable=True),
        sa.Column("whatsapp_language", sa.String(length=16), nullable=True),
        sa.Column(
            "whatsapp_parameters",
            postgresql.ARRAY(sa.String(length=80)),
            server_default=sa.text("'{}'"),
            nullable=False,
        ),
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
        sa.Column("archived_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("version", sa.Integer(), nullable=False),
        sa.CheckConstraint(
            "channel = 'email' OR subject_template IS NULL",
            name=op.f("ck_message_templates_subject_only_for_email"),
        ),
        sa.CheckConstraint(
            "channel IN ('email', 'whatsapp')", name=op.f("ck_message_templates_channel_valid")
        ),
        sa.CheckConstraint(
            "locale ~ '^[a-z]{2}(-[A-Z]{2})?$'", name=op.f("ck_message_templates_locale_format")
        ),
        sa.CheckConstraint(
            "purpose IN ('quote_cover', 'si_to_forwarder', 'shipment_advice', 'payment_reminder', 'document_cover', 'general')",
            name=op.f("ck_message_templates_purpose_valid"),
        ),
        sa.CheckConstraint(
            "subject_type IS NULL OR subject_type IN ('party', 'product', 'requirement', 'quotation', 'sales_order', 'purchase_order', 'shipment', 'document', 'letter_of_credit', 'invoice', 'payment', 'message_thread', 'task', 'company_registration')",
            name=op.f("ck_message_templates_subject_type_valid"),
        ),
        sa.CheckConstraint(
            "(whatsapp_template_name IS NULL) = (whatsapp_language IS NULL)",
            name=op.f("ck_message_templates_whatsapp_template_complete"),
        ),
        sa.CheckConstraint(
            "length(body_template) BETWEEN 1 AND 20000", name=op.f("ck_message_templates_body_size")
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_message_templates")),
    )
    op.create_index(
        "ix_message_templates_purpose",
        "message_templates",
        ["tenant_id", "purpose", "channel"],
        unique=False,
    )
    op.create_index(
        op.f("ix_message_templates_tenant_id"), "message_templates", ["tenant_id"], unique=False
    )
    op.create_index(
        "uq_message_templates_name_live",
        "message_templates",
        ["tenant_id", "name"],
        unique=True,
        postgresql_where=sa.text("archived_at IS NULL"),
    )
    op.create_table(
        "outbound_messages",
        sa.Column("subject_type", sa.String(length=40), nullable=False),
        sa.Column("subject_id", sa.Uuid(), nullable=False),
        sa.Column("channel", sa.String(length=16), nullable=False),
        sa.Column("party_id", sa.Uuid(), nullable=False),
        sa.Column("contact_ids", postgresql.ARRAY(sa.Uuid()), nullable=False),
        sa.Column("subject", sa.String(length=300), nullable=True),
        sa.Column("body", sa.Text(), nullable=False),
        sa.Column("preview", sa.String(length=300), nullable=False),
        sa.Column(
            "attachments",
            postgresql.ARRAY(sa.Uuid()),
            server_default=sa.text("'{}'"),
            nullable=False,
        ),
        sa.Column("template_id", sa.Uuid(), nullable=True),
        sa.Column("whatsapp_template_name", sa.String(length=512), nullable=True),
        sa.Column("thread_id", sa.Uuid(), nullable=True),
        sa.Column("approval_id", sa.Uuid(), nullable=False),
        sa.Column("outbox_item_id", sa.Uuid(), nullable=False),
        sa.Column("send_at", sa.DateTime(timezone=True), nullable=True),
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
            "channel IN ('email', 'whatsapp')", name=op.f("ck_outbound_messages_channel_valid")
        ),
        sa.CheckConstraint(
            "subject_type IN ('party', 'product', 'requirement', 'quotation', 'sales_order', 'purchase_order', 'shipment', 'document', 'letter_of_credit', 'invoice', 'payment', 'message_thread', 'task', 'company_registration')",
            name=op.f("ck_outbound_messages_subject_type_valid"),
        ),
        sa.CheckConstraint(
            "cardinality(contact_ids) >= 1", name=op.f("ck_outbound_messages_has_recipients")
        ),
        sa.ForeignKeyConstraint(
            ["approval_id"],
            ["approvals.id"],
            name=op.f("fk_outbound_messages_approval_id_approvals"),
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["outbox_item_id"],
            ["outbox.id"],
            name=op.f("fk_outbound_messages_outbox_item_id_outbox"),
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["party_id"],
            ["parties.id"],
            name=op.f("fk_outbound_messages_party_id_parties"),
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["template_id"],
            ["message_templates.id"],
            name=op.f("fk_outbound_messages_template_id_message_templates"),
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["thread_id"],
            ["message_threads.id"],
            name=op.f("fk_outbound_messages_thread_id_message_threads"),
            ondelete="SET NULL",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_outbound_messages")),
        sa.UniqueConstraint("outbox_item_id", name=op.f("uq_outbound_messages_outbox_item_id")),
    )
    op.create_index(
        op.f("ix_outbound_messages_approval_id"), "outbound_messages", ["approval_id"], unique=False
    )
    op.create_index(
        "ix_outbound_messages_party",
        "outbound_messages",
        ["tenant_id", "party_id", "created_at"],
        unique=False,
    )
    op.create_index(
        "ix_outbound_messages_subject",
        "outbound_messages",
        ["tenant_id", "subject_type", "subject_id", "created_at"],
        unique=False,
    )
    op.create_index(
        op.f("ix_outbound_messages_tenant_id"), "outbound_messages", ["tenant_id"], unique=False
    )
    op.create_index(
        "ix_outbound_messages_thread",
        "outbound_messages",
        ["thread_id"],
        unique=False,
        postgresql_where=sa.text("thread_id IS NOT NULL"),
    )
    op.create_table(
        "document_data_overrides",
        sa.Column("document_id", sa.Uuid(), nullable=False),
        sa.Column("generated_document_id", sa.Uuid(), nullable=False),
        sa.Column("path", sa.String(length=200), nullable=False),
        sa.Column(
            "old_value", postgresql.JSONB(none_as_null=True, astext_type=sa.Text()), nullable=True
        ),
        sa.Column(
            "new_value", postgresql.JSONB(none_as_null=True, astext_type=sa.Text()), nullable=True
        ),
        sa.Column("reason", sa.Text(), nullable=True),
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
            "path ~ '^[a-z_][a-z0-9_]*(\\.[a-z0-9_]+)*$'",
            name=op.f("ck_document_data_overrides_path_format"),
        ),
        sa.ForeignKeyConstraint(
            ["document_id"],
            ["documents.id"],
            name=op.f("fk_document_data_overrides_document_id_documents"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["generated_document_id"],
            ["generated_documents.id"],
            name=op.f("fk_document_data_overrides_generated_document_id_generated_documents"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_document_data_overrides")),
    )
    op.create_index(
        "ix_document_data_overrides_document",
        "document_data_overrides",
        ["tenant_id", "document_id", "created_at"],
        unique=False,
    )
    op.create_index(
        op.f("ix_document_data_overrides_generated_document_id"),
        "document_data_overrides",
        ["generated_document_id"],
        unique=False,
    )
    op.create_index(
        op.f("ix_document_data_overrides_tenant_id"),
        "document_data_overrides",
        ["tenant_id"],
        unique=False,
    )
    op.add_column("documents", sa.Column("issuer_party_id", sa.Uuid(), nullable=True))
    op.add_column("documents", sa.Column("issuer_name", sa.String(length=300), nullable=True))
    op.add_column(
        "documents",
        sa.Column("row_version", sa.Integer(), server_default=sa.text("1"), nullable=False),
    )
    op.add_column("documents", sa.Column("archived_at", sa.DateTime(timezone=True), nullable=True))
    op.add_column("documents", sa.Column("locked_at", sa.DateTime(timezone=True), nullable=True))
    op.add_column("documents", sa.Column("locked_by", sa.Uuid(), nullable=True))
    op.add_column("documents", sa.Column("revision_reason", sa.Text(), nullable=True))
    op.create_index(
        "ix_documents_issuer_party_id",
        "documents",
        ["issuer_party_id"],
        unique=False,
        postgresql_where=sa.text("issuer_party_id IS NOT NULL"),
    )
    op.create_foreign_key(
        op.f("fk_documents_issuer_party_id_parties"),
        "documents",
        "parties",
        ["issuer_party_id"],
        ["id"],
        ondelete="SET NULL",
    )
    op.add_column(
        "generated_documents",
        sa.Column("base_context", postgresql.JSONB(astext_type=sa.Text()), nullable=True),
    )
    op.add_column(
        "generated_documents",
        sa.Column(
            "overrides",
            postgresql.JSONB(astext_type=sa.Text()),
            server_default=sa.text("'{}'::jsonb"),
            nullable=False,
        ),
    )
    op.add_column(
        "generated_documents",
        sa.Column("version", sa.Integer(), server_default=sa.text("1"), nullable=False),
    )
    op.add_column("message_threads", sa.Column("assigned_to", sa.Uuid(), nullable=True))
    op.add_column(
        "message_threads", sa.Column("assigned_at", sa.DateTime(timezone=True), nullable=True)
    )
    op.add_column(
        "message_threads", sa.Column("read_at", sa.DateTime(timezone=True), nullable=True)
    )
    op.add_column("message_threads", sa.Column("read_by", sa.Uuid(), nullable=True))
    op.add_column(
        "message_threads", sa.Column("archived_at", sa.DateTime(timezone=True), nullable=True)
    )
    op.add_column(
        "message_threads",
        sa.Column("version", sa.Integer(), server_default=sa.text("1"), nullable=False),
    )
    op.create_index(
        "ix_message_threads_assigned_to",
        "message_threads",
        ["tenant_id", "assigned_to"],
        unique=False,
        postgresql_where=sa.text("assigned_to IS NOT NULL"),
    )

    op.create_check_constraint("ck_documents_row_version_positive", "documents", "row_version >= 1")
    _doc_type_checks(_NEW_DOC_TYPES)
    _approval_checks(manual=True)
    op.execute(BANK_COVER_TYPE)
    for table in NEW_TABLES:
        for statement in tenant_rls_sql(table):
            op.execute(statement)


def downgrade() -> None:
    # Restoring the old value lists fails while rows use the new values (a person-sent approval,
    # a generated bill of exchange or bank letter): constraints are checked on every row, RLS or
    # not, so a downgrade never silently drops or rewrites them.
    _approval_checks(manual=False)
    _doc_type_checks(_OLD_DOC_TYPES)
    # Kept while documents of the type exist (the foreign key decides), as in migration 0024.
    op.execute(
        "DO $$ BEGIN DELETE FROM document_types WHERE code = 'BANK_COVER'; "
        "EXCEPTION WHEN foreign_key_violation THEN NULL; END $$"
    )
    op.drop_constraint("ck_documents_row_version_positive", "documents", type_="check")
    op.drop_index(
        "ix_message_threads_assigned_to",
        table_name="message_threads",
        postgresql_where=sa.text("assigned_to IS NOT NULL"),
    )
    op.drop_column("message_threads", "version")
    op.drop_column("message_threads", "archived_at")
    op.drop_column("message_threads", "read_by")
    op.drop_column("message_threads", "read_at")
    op.drop_column("message_threads", "assigned_at")
    op.drop_column("message_threads", "assigned_to")
    op.drop_column("generated_documents", "version")
    op.drop_column("generated_documents", "overrides")
    op.drop_column("generated_documents", "base_context")
    op.drop_constraint(
        op.f("fk_documents_issuer_party_id_parties"), "documents", type_="foreignkey"
    )
    op.drop_index(
        "ix_documents_issuer_party_id",
        table_name="documents",
        postgresql_where=sa.text("issuer_party_id IS NOT NULL"),
    )
    op.drop_column("documents", "revision_reason")
    op.drop_column("documents", "locked_by")
    op.drop_column("documents", "locked_at")
    op.drop_column("documents", "archived_at")
    op.drop_column("documents", "row_version")
    op.drop_column("documents", "issuer_name")
    op.drop_column("documents", "issuer_party_id")
    op.drop_index(
        op.f("ix_document_data_overrides_tenant_id"), table_name="document_data_overrides"
    )
    op.drop_index(
        op.f("ix_document_data_overrides_generated_document_id"),
        table_name="document_data_overrides",
    )
    op.drop_index("ix_document_data_overrides_document", table_name="document_data_overrides")
    op.drop_table("document_data_overrides")
    op.drop_index(
        "ix_outbound_messages_thread",
        table_name="outbound_messages",
        postgresql_where=sa.text("thread_id IS NOT NULL"),
    )
    op.drop_index(op.f("ix_outbound_messages_tenant_id"), table_name="outbound_messages")
    op.drop_index("ix_outbound_messages_subject", table_name="outbound_messages")
    op.drop_index("ix_outbound_messages_party", table_name="outbound_messages")
    op.drop_index(op.f("ix_outbound_messages_approval_id"), table_name="outbound_messages")
    op.drop_table("outbound_messages")
    op.drop_index(
        "uq_message_templates_name_live",
        table_name="message_templates",
        postgresql_where=sa.text("archived_at IS NULL"),
    )
    op.drop_index(op.f("ix_message_templates_tenant_id"), table_name="message_templates")
    op.drop_index("ix_message_templates_purpose", table_name="message_templates")
    op.drop_table("message_templates")

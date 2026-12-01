"""documents and messages: documents as records, generated-document data, messages from records,
message templates, inbox by hand

Revision ID: 0053
Revises: 0054
Create Date: 2026-12-01

ADRs 0094-0097 (Build 2, C3).

- `documents`: issuer (party or name), `row_version` (metadata ETag), `archived_at`, `locked_at`/
  `locked_by` (finalised), `revision_reason`.
- `generated_documents`: `base_context`, `overrides`, `version`; `DRAFT` (bill of exchange) joins
  the generated types (also on `document_templates`); `LC_COVER` becomes the bank covering letter
  for collections too (its registry name and description).
- `document_data_overrides` (tenant): who changed which value of a generated document, old -> new.
- `message_templates` and `outbound_messages` (tenant).
- `message_threads`: assignee, read and archived state, `version`.
- `approvals`: automation `manual` and route / route reason `sent_by_person` for a message a person
  sent themselves.

CHECK value lists are extended from what the database allows *now* (other modules add values in
parallel migrations), and the downgrade removes only the values added here.
"""

from __future__ import annotations

import re
from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

from app.db.rls import tenant_rls_sql

revision: str = "0053"
down_revision: str | None = "0054"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

NEW_TABLES = ("message_templates", "outbound_messages", "document_data_overrides")

# Values this migration adds to CHECK constraints other modules extend too.
ADDED: dict[tuple[str, str], tuple[str, ...]] = {
    ("document_templates", "document_type_code"): ("DRAFT",),
    ("generated_documents", "document_type_code"): ("DRAFT",),
    ("approvals", "automation"): ("manual",),
    ("approvals", "route"): ("sent_by_person",),
    ("approvals", "route_reason"): ("sent_by_person",),
}
# The new tables take the record kinds the record framework allows at this point.
SUBJECT_SOURCE = ("file_links", "subject_type")

LC_COVER_NEW = (
    "Bank covering letter (LC presentation or collection)",
    "Our letter to our bank with the documents: a presentation under a letter of credit or a "
    "collection (D/P, D/A, CAD)",
)
LC_COVER_OLD = (
    "LC presentation cover letter",
    "Our covering schedule when presenting documents under a letter of credit",
)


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


def _set(table: str, column: str, values: Sequence[str], *, nullable: bool = False) -> None:
    allowed = ", ".join(f"'{v}'" for v in values)
    expr = f"{column} IN ({allowed})"
    if nullable:
        expr = f"{column} IS NULL OR {expr}"
    op.execute(f"ALTER TABLE {table} DROP CONSTRAINT IF EXISTS {_name(table, column)}")
    op.execute(f"ALTER TABLE {table} ADD CONSTRAINT {_name(table, column)} CHECK ({expr})")


def _unforced(table: str, statement: str) -> None:
    """A statement over every tenant's rows: FORCE RLS hides them even from the owner, so it is
    lifted for this one statement, inside the migration's transaction."""
    op.execute(f"ALTER TABLE {table} NO FORCE ROW LEVEL SECURITY")
    op.execute(statement)
    op.execute(f"ALTER TABLE {table} FORCE ROW LEVEL SECURITY")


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
    for (table, column), values in ADDED.items():
        current = _live_values(table, column)
        _set(table, column, (*current, *(v for v in values if v not in current)))
    kinds = _live_values(*SUBJECT_SOURCE)
    _set("message_templates", "subject_type", kinds, nullable=True)
    _set("outbound_messages", "subject_type", kinds)
    op.execute(
        sa.text(
            "UPDATE document_types SET name = :n, description = :d WHERE code = 'LC_COVER'"
        ).bindparams(n=LC_COVER_NEW[0], d=LC_COVER_NEW[1])
    )
    for table in NEW_TABLES:
        for statement in tenant_rls_sql(table):
            op.execute(statement)


def downgrade() -> None:
    for table in reversed(NEW_TABLES):
        op.execute(f"DROP TABLE IF EXISTS {table} CASCADE")
    # Rows only the values added here allow go first (as migration 0026 does): person-sent
    # approvals, generated bills of exchange and their templates. Then exactly those values leave
    # the constraints; values other modules added stay.
    _unforced("approvals", "DELETE FROM approvals WHERE automation = 'manual'")
    for table in ("generated_documents", "document_templates"):
        _unforced(table, f"DELETE FROM {table} WHERE document_type_code = 'DRAFT'")
    for (table, column), values in ADDED.items():
        _set(table, column, tuple(v for v in _live_values(table, column) if v not in values))
    op.execute(
        sa.text(
            "UPDATE document_types SET name = :n, description = :d WHERE code = 'LC_COVER'"
        ).bindparams(n=LC_COVER_OLD[0], d=LC_COVER_OLD[1])
    )
    op.drop_constraint("ck_documents_row_version_positive", "documents", type_="check")
    op.drop_index(
        "ix_message_threads_assigned_to",
        table_name="message_threads",
        postgresql_where=sa.text("assigned_to IS NOT NULL"),
    )
    for column in ("version", "archived_at", "read_by", "read_at", "assigned_at", "assigned_to"):
        op.drop_column("message_threads", column)
    for column in ("version", "overrides", "base_context"):
        op.drop_column("generated_documents", column)
    op.drop_constraint(
        op.f("fk_documents_issuer_party_id_parties"), "documents", type_="foreignkey"
    )
    op.drop_index(
        "ix_documents_issuer_party_id",
        table_name="documents",
        postgresql_where=sa.text("issuer_party_id IS NOT NULL"),
    )
    for column in (
        "revision_reason",
        "locked_by",
        "locked_at",
        "archived_at",
        "row_version",
        "issuer_name",
        "issuer_party_id",
    ):
        op.drop_column("documents", column)

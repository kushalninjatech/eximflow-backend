"""document sets: documents of a shipment, ordered, merged into one PDF and sent

Revision ID: 0437
Revises: 0441
Create Date: 2026-12-04

Written by hand (ADR 0357).

- New tenant tables (forced RLS): `document_sets` (name, shipment, purpose, LC, recipient, status,
  the merged document and when, the last send's approval, note; versioned and archivable) and
  `document_set_items` (PK `(set_id, document_id)`, unique `(set_id, position)`, originals and
  copies; cascaded with their set).
- `document_types` gets `DOCUMENT_SET`, the type of the merged file (a registered document type,
  not a compose type).

Reversible: the downgrade drops both tables and removes `DOCUMENT_SET` unless documents of the
type still exist (as migration 0063 does).
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

from app.db.rls import tenant_rls_sql

revision: str = "0437"
down_revision: str | None = "0441"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

SETS = "document_sets"
ITEMS = "document_set_items"
PURPOSES = "'bank_presentation', 'buyer', 'customs_broker', 'insurer', 'other'"
STATUSES = "'draft', 'merged', 'awaiting_approval', 'sent'"

DOCUMENT_SET_TYPE = """
INSERT INTO document_types
  (code, name, category, default_issuer_role, we_generate, directions, expected_fields,
   pack_code, description, sort_order, is_active)
VALUES
  ('DOCUMENT_SET', 'Document set', 'internal', NULL, true,
   ARRAY['export', 'import']::varchar[],
   ARRAY['document.date', 'lc.number']::varchar[],
   '_global',
   'Several documents of a shipment merged into one PDF, with a cover page listing them',
   900, true)
ON CONFLICT (code) DO NOTHING
"""


def _timestamps() -> list[sa.Column[object]]:
    return [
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
    op.execute(DOCUMENT_SET_TYPE)
    op.create_table(
        SETS,
        sa.Column("name", sa.String(length=120), nullable=False),
        sa.Column("shipment_id", sa.Uuid(), nullable=False),
        sa.Column("purpose", sa.String(length=20), nullable=False),
        sa.Column("lc_id", sa.Uuid(), nullable=True),
        sa.Column("recipient_party_id", sa.Uuid(), nullable=True),
        sa.Column("status", sa.String(length=20), nullable=False),
        sa.Column("merged_document_id", sa.Uuid(), nullable=True),
        sa.Column("merged_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("approval_id", sa.Uuid(), nullable=True),
        sa.Column("note", sa.Text(), nullable=True),
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("tenant_id", sa.Uuid(), nullable=False),
        *_timestamps(),
        sa.Column("created_by", sa.Uuid(), nullable=True),
        sa.Column("updated_by", sa.Uuid(), nullable=True),
        sa.Column("archived_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("version", sa.Integer(), nullable=False),
        sa.CheckConstraint(f"purpose IN ({PURPOSES})", name=op.f("ck_document_sets_purpose_valid")),
        sa.CheckConstraint(f"status IN ({STATUSES})", name=op.f("ck_document_sets_status_valid")),
        sa.CheckConstraint("version >= 1", name=op.f("ck_document_sets_version_positive")),
        sa.ForeignKeyConstraint(
            ["shipment_id"],
            ["shipments.id"],
            name=op.f("fk_document_sets_shipment_id_shipments"),
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["lc_id"],
            ["letters_of_credit.id"],
            name=op.f("fk_document_sets_lc_id_letters_of_credit"),
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["recipient_party_id"],
            ["parties.id"],
            name=op.f("fk_document_sets_recipient_party_id_parties"),
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["merged_document_id"],
            ["documents.id"],
            name=op.f("fk_document_sets_merged_document_id_documents"),
            ondelete="RESTRICT",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_document_sets")),
    )
    op.create_index(op.f("ix_document_sets_tenant_id"), SETS, ["tenant_id"], unique=False)
    op.create_index(op.f("ix_document_sets_lc_id"), SETS, ["lc_id"], unique=False)
    op.create_index(
        op.f("ix_document_sets_recipient_party_id"), SETS, ["recipient_party_id"], unique=False
    )
    op.create_index(
        op.f("ix_document_sets_merged_document_id"), SETS, ["merged_document_id"], unique=False
    )
    op.create_index(
        "ix_document_sets_shipment",
        SETS,
        ["tenant_id", "shipment_id", "created_at", "id"],
        unique=False,
    )
    for stmt in tenant_rls_sql(SETS):
        op.execute(stmt)

    op.create_table(
        ITEMS,
        sa.Column("set_id", sa.Uuid(), nullable=False),
        sa.Column("document_id", sa.Uuid(), nullable=False),
        sa.Column("position", sa.Integer(), nullable=False),
        sa.Column("originals", sa.Integer(), nullable=False),
        sa.Column("copies", sa.Integer(), nullable=False),
        sa.Column("tenant_id", sa.Uuid(), nullable=False),
        sa.CheckConstraint("position >= 1", name=op.f("ck_document_set_items_position_positive")),
        sa.CheckConstraint("originals >= 0", name=op.f("ck_document_set_items_originals_nonneg")),
        sa.CheckConstraint("copies >= 0", name=op.f("ck_document_set_items_copies_nonneg")),
        sa.ForeignKeyConstraint(
            ["set_id"],
            [f"{SETS}.id"],
            name=op.f("fk_document_set_items_set_id_document_sets"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["document_id"],
            ["documents.id"],
            name=op.f("fk_document_set_items_document_id_documents"),
            ondelete="RESTRICT",
        ),
        sa.PrimaryKeyConstraint("set_id", "document_id", name=op.f("pk_document_set_items")),
        sa.UniqueConstraint("set_id", "position", name=op.f("uq_document_set_items_set_id")),
    )
    op.create_index(op.f("ix_document_set_items_tenant_id"), ITEMS, ["tenant_id"], unique=False)
    op.create_index(op.f("ix_document_set_items_document_id"), ITEMS, ["document_id"], unique=False)
    for stmt in tenant_rls_sql(ITEMS):
        op.execute(stmt)


def downgrade() -> None:
    op.drop_index(op.f("ix_document_set_items_document_id"), table_name=ITEMS)
    op.drop_index(op.f("ix_document_set_items_tenant_id"), table_name=ITEMS)
    op.drop_table(ITEMS)
    op.drop_index("ix_document_sets_shipment", table_name=SETS)
    op.drop_index(op.f("ix_document_sets_merged_document_id"), table_name=SETS)
    op.drop_index(op.f("ix_document_sets_recipient_party_id"), table_name=SETS)
    op.drop_index(op.f("ix_document_sets_lc_id"), table_name=SETS)
    op.drop_index(op.f("ix_document_sets_tenant_id"), table_name=SETS)
    op.drop_table(SETS)
    # Kept while documents of the type exist (forced RLS hides them from this role, so the
    # foreign key decides), as migration 0063 does for SHIPPING_ADVICE.
    op.execute(
        "DO $$ BEGIN DELETE FROM document_types WHERE code = 'DOCUMENT_SET'; "
        "EXCEPTION WHEN foreign_key_violation THEN NULL; END $$"
    )

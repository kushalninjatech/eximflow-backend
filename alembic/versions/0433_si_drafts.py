"""si drafts: the editable shipping instructions of a shipment

Revision ID: 0433
Revises: 0499
Create Date: 2026-12-04

Written by hand (ADR 0353).

New tenant table `shipping_instruction_drafts` (forced RLS): one row per shipment (unique
`shipment_id`) holding only the fields a person corrected on top of master data (`edits` JSONB),
the `version` the draft is at, and what became of it: the SI document drafted from it
(`document_id`, `generated_document_id`, `doc_number`, `drafted_version`) and the message that sent
it (`sent_message_id`, `sent_at`). Reversible.
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

from app.db.rls import tenant_rls_sql

revision: str = "0433"
down_revision: str | None = "0499"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

TABLE = "shipping_instruction_drafts"


def upgrade() -> None:
    op.create_table(
        TABLE,
        sa.Column("shipment_id", sa.Uuid(), nullable=False),
        sa.Column(
            "edits",
            postgresql.JSONB(astext_type=sa.Text()),
            server_default=sa.text("'{}'::jsonb"),
            nullable=False,
        ),
        sa.Column("document_id", sa.Uuid(), nullable=True),
        sa.Column("generated_document_id", sa.Uuid(), nullable=True),
        sa.Column("doc_number", sa.String(length=100), nullable=True),
        sa.Column("drafted_version", sa.Integer(), nullable=True),
        sa.Column("sent_message_id", sa.Uuid(), nullable=True),
        sa.Column("sent_at", sa.DateTime(timezone=True), nullable=True),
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
            "version >= 1", name=op.f("ck_shipping_instruction_drafts_version_positive")
        ),
        sa.CheckConstraint(
            "drafted_version IS NULL OR drafted_version >= 1",
            name=op.f("ck_shipping_instruction_drafts_drafted_version_positive"),
        ),
        sa.ForeignKeyConstraint(
            ["shipment_id"],
            ["shipments.id"],
            name=op.f("fk_shipping_instruction_drafts_shipment_id_shipments"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_shipping_instruction_drafts")),
        sa.UniqueConstraint("shipment_id", name=op.f("uq_shipping_instruction_drafts_shipment_id")),
    )
    op.create_index(
        op.f("ix_shipping_instruction_drafts_tenant_id"), TABLE, ["tenant_id"], unique=False
    )
    for stmt in tenant_rls_sql(TABLE):
        op.execute(stmt)


def downgrade() -> None:
    op.drop_index(op.f("ix_shipping_instruction_drafts_tenant_id"), table_name=TABLE)
    op.drop_table(TABLE)

"""dg declarations: the dangerous goods declaration of a shipment

Revision ID: 0432
Revises: 0431
Create Date: 2026-12-04

Written by hand (ADR 0352).

New tenant table `dg_declarations` (forced RLS): one row per shipment (unique `shipment_id`)
holding only what a person adds to the products' DG data: the 24-hour emergency contact, the
signatory, the place of signing, the container packing certificate's signatory, additional
information and per-line details (`line_details` JSONB: technical name, limited quantity, net
quantity). `status` is `draft` or `final`; a final declaration names the DGD generated from it
(`document_id`, `generated_document_id`, `doc_number`, `finalized_at`). Reversible.
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

from app.db.rls import tenant_rls_sql

revision: str = "0432"
down_revision: str | None = "0431"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

TABLE = "dg_declarations"


def upgrade() -> None:
    op.create_table(
        TABLE,
        sa.Column("shipment_id", sa.Uuid(), nullable=False),
        sa.Column("status", sa.String(length=8), server_default=sa.text("'draft'"), nullable=False),
        sa.Column("emergency_contact_name", sa.String(length=120), nullable=True),
        sa.Column("emergency_contact_phone", sa.String(length=32), nullable=True),
        sa.Column("signatory_name", sa.String(length=120), nullable=True),
        sa.Column("signatory_position", sa.String(length=120), nullable=True),
        sa.Column("place_of_signing", sa.String(length=120), nullable=True),
        sa.Column("signed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("packing_certificate_name", sa.String(length=120), nullable=True),
        sa.Column("additional_information", sa.Text(), nullable=True),
        sa.Column(
            "line_details",
            postgresql.JSONB(astext_type=sa.Text()),
            server_default=sa.text("'{}'::jsonb"),
            nullable=False,
        ),
        sa.Column("document_id", sa.Uuid(), nullable=True),
        sa.Column("generated_document_id", sa.Uuid(), nullable=True),
        sa.Column("doc_number", sa.String(length=40), nullable=True),
        sa.Column("finalized_at", sa.DateTime(timezone=True), nullable=True),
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
            "status IN ('draft', 'final')", name=op.f("ck_dg_declarations_status_valid")
        ),
        sa.CheckConstraint("version >= 1", name=op.f("ck_dg_declarations_version_positive")),
        sa.ForeignKeyConstraint(
            ["shipment_id"],
            ["shipments.id"],
            name=op.f("fk_dg_declarations_shipment_id_shipments"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["document_id"],
            ["documents.id"],
            name=op.f("fk_dg_declarations_document_id_documents"),
            ondelete="RESTRICT",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_dg_declarations")),
        sa.UniqueConstraint("shipment_id", name=op.f("uq_dg_declarations_shipment_id")),
    )
    op.create_index(op.f("ix_dg_declarations_tenant_id"), TABLE, ["tenant_id"], unique=False)
    for stmt in tenant_rls_sql(TABLE):
        op.execute(stmt)


def downgrade() -> None:
    op.drop_index(op.f("ix_dg_declarations_tenant_id"), table_name=TABLE)
    op.drop_table(TABLE)

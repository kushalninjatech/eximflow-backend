"""per-buyer template variants

Revision ID: 0439
Revises: 0122
Create Date: 2026-12-03

Written by hand (ADR 0358). One new tenant table with forced RLS: `template_buyer_variants`, a
buyer's own choices (language, layout switches, wording by slot) for one document type. At most one
live variant per (tenant, document type, buyer). Not related to `document_templates.variant`, the
named layout of a template.

The reserved parent in the ticket was "0075"; the chain on `dev` now ends at 0122, so this revises
that (one head on the branch).
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

from app.db.rls import tenant_rls_sql

revision: str = "0439"
down_revision: str | None = "0122"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

TABLE = "template_buyer_variants"
# The compose document types as of this migration (frozen: a later type needs its own migration).
DOC_TYPES = (
    "PI",
    "CI",
    "PL",
    "SI",
    "VGM",
    "COO",
    "DGD",
    "INS",
    "LC_COVER",
    "DRAFT",
    "QUOTATION",
    "SUPPLIER_PO",
    "BC",
    "SHIPPING_ADVICE",
    "LC_TERMS",
    "COA",
)


def upgrade() -> None:
    types = ", ".join(f"'{t}'" for t in DOC_TYPES)
    op.create_table(
        TABLE,
        sa.Column("document_type_code", sa.String(length=20), nullable=False),
        sa.Column("party_id", sa.Uuid(), nullable=False),
        sa.Column("locale", sa.String(length=8), nullable=False),
        sa.Column("template_id", sa.Uuid(), nullable=True),
        sa.Column("options", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column("wording", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column("notes", sa.Text(), nullable=True),
        sa.Column("archived_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("version", sa.Integer(), nullable=False),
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
            f"document_type_code IN ({types})",
            name=op.f("ck_template_buyer_variants_document_type_code_valid"),
        ),
        sa.CheckConstraint(
            "locale ~ '^[a-z]{2}(-[A-Z]{2})?$'",
            name=op.f("ck_template_buyer_variants_locale_format"),
        ),
        sa.ForeignKeyConstraint(
            ["party_id"],
            ["parties.id"],
            name=op.f("fk_template_buyer_variants_party_id_parties"),
        ),
        sa.ForeignKeyConstraint(
            ["template_id"],
            ["document_templates.id"],
            name=op.f("fk_template_buyer_variants_template_id_document_templates"),
            ondelete="SET NULL",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_template_buyer_variants")),
    )
    op.create_index(op.f("ix_template_buyer_variants_tenant_id"), TABLE, ["tenant_id"])
    op.create_index("ix_template_buyer_variants_party", TABLE, ["party_id"])
    op.create_index(
        "uq_template_buyer_variants_live",
        TABLE,
        ["tenant_id", "document_type_code", "party_id"],
        unique=True,
        postgresql_where=sa.text("archived_at IS NULL"),
    )
    for stmt in tenant_rls_sql(TABLE):
        op.execute(stmt)


def downgrade() -> None:
    op.drop_index("uq_template_buyer_variants_live", table_name=TABLE)
    op.drop_index("ix_template_buyer_variants_party", table_name=TABLE)
    op.drop_index(op.f("ix_template_buyer_variants_tenant_id"), table_name=TABLE)
    op.drop_table(TABLE)

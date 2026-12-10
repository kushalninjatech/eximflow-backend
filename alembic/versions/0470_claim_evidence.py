"""claim_evidence: the documents attached to a claim, each with its kind and a note

Revision ID: 0470
Revises: 0611
Create Date: 2026-12-10

Written by hand (ADR 0378, CLM-02 evidence section).

`down_revision` is "0611", the live head when the ticket was built, not the "0469" it reserved: the
chain has moved on since (ADR 0006).

- New tenant table (forced RLS): `claim_evidence` links a claim to a stored document with its
  `kind` and a `note`. A document can be on a claim once (unique `claim_id, document_id`).
  Removing evidence deletes only the link; the document stays.
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

from app.db.rls import tenant_rls_sql

revision: str = "0470"
down_revision: str | None = "0611"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

KINDS = (
    "photo",
    "survey_report",
    "lab_report",
    "invoice",
    "packing_list",
    "bill_of_lading",
    "delivery_receipt",
    "correspondence",
    "credit_note",
    "other",
)


def upgrade() -> None:
    listed = ", ".join(f"'{k}'" for k in KINDS)
    op.create_table(
        "claim_evidence",
        sa.Column("claim_id", sa.Uuid(), nullable=False),
        sa.Column("document_id", sa.Uuid(), nullable=False),
        sa.Column("kind", sa.String(length=24), nullable=False),
        sa.Column("note", sa.String(length=500), nullable=True),
        sa.Column("created_by", sa.Uuid(), nullable=True),
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("tenant_id", sa.Uuid(), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.CheckConstraint(f"kind IN ({listed})", name=op.f("ck_claim_evidence_kind_valid")),
        sa.ForeignKeyConstraint(
            ["claim_id"],
            ["claims.id"],
            name=op.f("fk_claim_evidence_claim_id_claims"),
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["document_id"],
            ["documents.id"],
            name=op.f("fk_claim_evidence_document_id_documents"),
            ondelete="RESTRICT",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_claim_evidence")),
        sa.UniqueConstraint("claim_id", "document_id", name="uq_claim_evidence_claim_document"),
    )
    op.create_index(op.f("ix_claim_evidence_tenant_id"), "claim_evidence", ["tenant_id"])
    op.create_index("ix_claim_evidence_claim", "claim_evidence", ["tenant_id", "claim_id"])
    op.create_index(op.f("ix_claim_evidence_document_id"), "claim_evidence", ["document_id"])
    for stmt in tenant_rls_sql("claim_evidence"):
        op.execute(stmt)


def downgrade() -> None:
    op.drop_index(op.f("ix_claim_evidence_document_id"), table_name="claim_evidence")
    op.drop_index("ix_claim_evidence_claim", table_name="claim_evidence")
    op.drop_index(op.f("ix_claim_evidence_tenant_id"), table_name="claim_evidence")
    op.drop_table("claim_evidence")

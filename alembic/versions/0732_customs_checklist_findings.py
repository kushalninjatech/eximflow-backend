"""customs checklist findings: the broker's checklist compared field by field with our records

Revision ID: 0732
Revises: 0748
Create Date: 2026-12-10

Ticket #647 (ADR 0720).

- New tenant table `customs_checklist_findings` (forced RLS): one row per field or item line of a
  checklist version, its result (match / blocking / check / not_read / no_reference), both
  values as shown, the round status against the previous version and the person's decision.
- `customs_checklists.compared_at` (nullable): when the version was last compared.

Downgrade drops both.
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

from app.db.rls import tenant_rls_sql

revision: str = "0732"
down_revision: str | None = "0748"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

TABLE = "customs_checklist_findings"


def upgrade() -> None:
    op.add_column(
        "customs_checklists",
        sa.Column("compared_at", sa.DateTime(timezone=True), nullable=True),
    )
    op.create_table(
        TABLE,
        sa.Column("checklist_id", sa.Uuid(), nullable=False),
        sa.Column("field_key", sa.String(length=80), nullable=False),
        sa.Column("row_ref", sa.String(length=64), nullable=True),
        sa.Column("result", sa.String(length=16), nullable=False),
        sa.Column("rule", sa.String(length=48), nullable=False),
        sa.Column("checklist_value", sa.Text(), nullable=True),
        sa.Column("our_value", sa.Text(), nullable=True),
        sa.Column("our_source", sa.String(length=48), nullable=True),
        sa.Column("document_field_id", sa.Uuid(), nullable=True),
        sa.Column(
            "checklist_confirmed", sa.Boolean(), server_default=sa.text("false"), nullable=False
        ),
        sa.Column("round_status", sa.String(length=24), nullable=True),
        sa.Column("decision", sa.String(length=16), nullable=True),
        sa.Column("decision_note", sa.Text(), nullable=True),
        sa.Column("decided_by", sa.Uuid(), nullable=True),
        sa.Column("decided_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("tenant_id", sa.Uuid(), nullable=False),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column(
            "updated_at", sa.DateTime(timezone=True), server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column("created_by", sa.Uuid(), nullable=True),
        sa.Column("updated_by", sa.Uuid(), nullable=True),
        sa.Column("version", sa.Integer(), nullable=False),
        sa.CheckConstraint(
            "result IN ('match', 'blocking', 'check', 'not_read', 'no_reference')",
            name=op.f("ck_customs_checklist_findings_result_valid"),
        ),
        sa.CheckConstraint(
            "round_status IS NULL OR round_status IN ('fixed', 'still_open', 'changed_unasked')",
            name=op.f("ck_customs_checklist_findings_round_status_valid"),
        ),
        sa.CheckConstraint(
            "decision IS NULL OR decision IN ('ask_broker', 'broker_right', 'dismissed')",
            name=op.f("ck_customs_checklist_findings_decision_valid"),
        ),
        sa.CheckConstraint(
            "(decision IS NULL) = (decided_at IS NULL)",
            name=op.f("ck_customs_checklist_findings_decided_has_time"),
        ),
        sa.CheckConstraint(
            "decision IS NULL OR result IN ('blocking', 'check')",
            name=op.f("ck_customs_checklist_findings_decision_decidable"),
        ),
        sa.ForeignKeyConstraint(
            ["checklist_id"],
            ["customs_checklists.id"],
            name=op.f("fk_customs_checklist_findings_checklist_id_customs_checklists"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["document_field_id"],
            ["document_fields.id"],
            name=op.f("fk_customs_checklist_findings_document_field_id_document_fields"),
            ondelete="SET NULL",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_customs_checklist_findings")),
        sa.UniqueConstraint(
            "checklist_id",
            "field_key",
            "row_ref",
            name=op.f("uq_customs_checklist_findings_checklist_id"),
            postgresql_nulls_not_distinct=True,
        ),
    )  # fmt: skip
    op.create_index(
        op.f("ix_customs_checklist_findings_checklist_id"), TABLE, ["checklist_id"], unique=False
    )
    op.create_index(
        op.f("ix_customs_checklist_findings_tenant_id"), TABLE, ["tenant_id"], unique=False
    )
    for statement in tenant_rls_sql(TABLE):
        op.execute(statement)


def downgrade() -> None:
    op.drop_index(op.f("ix_customs_checklist_findings_tenant_id"), table_name=TABLE)
    op.drop_index(op.f("ix_customs_checklist_findings_checklist_id"), table_name=TABLE)
    op.drop_table(TABLE)
    op.drop_column("customs_checklists", "compared_at")

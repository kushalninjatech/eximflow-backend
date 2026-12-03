"""entity_e_invoice_scopes: which e-invoicing schemes a legal entity is in scope of

Revision ID: 0353
Revises: 0352
Create Date: 2026-12-03

One row per (entity, scheme code), tenant-stated (EximFlow can't know a tenant's turnover). Forced
RLS. Reserved as 0353 with `down_revision` 0075 in the ticket; chained on the branch's head.
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

from app.db.rls import tenant_rls_sql

revision: str = "0353"
down_revision: str | None = "0352"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

TABLE = "entity_e_invoice_scopes"


def upgrade() -> None:
    op.create_table(
        TABLE,
        sa.Column("entity_id", sa.Uuid(), nullable=False),
        sa.Column("scheme_code", sa.String(length=32), nullable=False),
        sa.Column("in_scope", sa.Boolean(), nullable=False),
        sa.Column("since", sa.Date(), nullable=True),
        sa.Column("basis", sa.String(length=300), nullable=True),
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
        sa.ForeignKeyConstraint(
            ["entity_id"],
            ["legal_entities.id"],
            name=op.f("fk_entity_e_invoice_scopes_entity_id_legal_entities"),
            ondelete="RESTRICT",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_entity_e_invoice_scopes")),
    )
    op.create_index(op.f("ix_entity_e_invoice_scopes_tenant_id"), TABLE, ["tenant_id"])
    op.create_index(op.f("ix_entity_e_invoice_scopes_entity_id"), TABLE, ["entity_id"])
    op.create_index(
        "uq_entity_e_invoice_scopes_scheme",
        TABLE,
        ["tenant_id", "entity_id", "scheme_code"],
        unique=True,
    )
    for stmt in tenant_rls_sql(TABLE):
        op.execute(stmt)


def downgrade() -> None:
    op.drop_table(TABLE)

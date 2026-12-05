"""export-control decisions per sales-order line and regime

Revision ID: 0582
Revises: 0532
Create Date: 2026-12-05

Written by hand (#116, ADR 0284).

New tenant table (forced RLS):
- `export_control_decisions`: a person's decision for one sales-order line under one regime (no
  licence needed with the reason, or the licence that covers it; the catch-all answers for a
  product not on the list, and an owner-level override of a "yes"), for the product and code it
  was made for. One per line and regime; it goes with its line when a draft's lines are replaced.

Confirming the order and filing its export declaration check these; clearing the declaration draws
the licence down (`export_licence_drawdowns`, migration 0355).
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

from app.db.rls import tenant_rls_sql

revision: str = "0582"
down_revision: str | None = "0532"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

TABLE = "export_control_decisions"


def upgrade() -> None:
    t = TABLE
    op.create_table(
        t,
        sa.Column("sales_order_id", sa.Uuid(), nullable=False),
        sa.Column("sales_order_line_id", sa.Uuid(), nullable=False),
        sa.Column("regime", sa.String(length=24), nullable=False),
        sa.Column("product_id", sa.Uuid(), nullable=False),
        sa.Column("code", sa.String(length=32), nullable=True),
        sa.Column("licence_required", sa.Boolean(), nullable=False),
        sa.Column("licence_id", sa.Uuid(), nullable=True),
        sa.Column("reason", sa.Text(), nullable=True),
        sa.Column("catch_all", postgresql.JSONB(astext_type=sa.Text()), nullable=True),
        sa.Column("decided_by", sa.Uuid(), nullable=True),
        sa.Column("decided_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("overridden_by", sa.Uuid(), nullable=True),
        sa.Column("overridden_at", sa.DateTime(timezone=True), nullable=True),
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
        sa.CheckConstraint("length(trim(regime)) > 0", name=op.f(f"ck_{t}_regime_not_blank")),
        sa.CheckConstraint(
            "code IS NULL OR length(trim(code)) > 0", name=op.f(f"ck_{t}_code_not_blank")
        ),
        sa.CheckConstraint(
            "licence_id IS NULL OR licence_required", name=op.f(f"ck_{t}_licence_when_required")
        ),
        sa.CheckConstraint(
            "reason IS NULL OR length(trim(reason)) > 0", name=op.f(f"ck_{t}_reason_not_blank")
        ),
        sa.CheckConstraint(
            "catch_all IS NULL OR jsonb_typeof(catch_all) = 'object'",
            name=op.f(f"ck_{t}_catch_all_object"),
        ),
        sa.CheckConstraint(
            "(overridden_by IS NULL) = (overridden_at IS NULL)",
            name=op.f(f"ck_{t}_override_complete"),
        ),
        sa.ForeignKeyConstraint(
            ["sales_order_id"],
            ["sales_orders.id"],
            name=op.f(f"fk_{t}_sales_order_id_sales_orders"),
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["sales_order_line_id"],
            ["sales_order_lines.id"],
            # The naming convention's name, shortened by SQLAlchemy to Postgres's 63 characters.
            name=op.f(f"fk_{t}_sales_order_line_id_sales_o_8a40"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["product_id"],
            ["products.id"],
            name=op.f(f"fk_{t}_product_id_products"),
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["licence_id"],
            ["export_licences.id"],
            name=op.f(f"fk_{t}_licence_id_export_licences"),
            ondelete="RESTRICT",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f(f"pk_{t}")),
    )
    op.create_index(op.f(f"ix_{t}_tenant_id"), t, ["tenant_id"])
    op.create_index(op.f(f"ix_{t}_sales_order_line_id"), t, ["sales_order_line_id"])
    op.create_index(op.f(f"ix_{t}_product_id"), t, ["product_id"])
    op.create_index(op.f(f"ix_{t}_licence_id"), t, ["licence_id"])
    op.create_index(f"ix_{t}_order", t, ["tenant_id", "sales_order_id"])
    op.create_index(
        f"uq_{t}_line_regime", t, ["tenant_id", "sales_order_line_id", "regime"], unique=True
    )
    for stmt in tenant_rls_sql(t):
        op.execute(stmt)


def downgrade() -> None:
    # Dropping the table drops its indexes, constraints and policy with it.
    op.drop_table(TABLE)

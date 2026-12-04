"""origin worksheets: FTA rules-of-origin evidence per product and agreement

Revision ID: 0358
Revises: 0433
Create Date: 2026-12-04

Written by hand (ADR 0287).

New tenant table `origin_worksheets` (forced RLS): one product's bill of materials, price and HS
code checked against one trade agreement's product-specific rule, with the computed result
(`result` JSONB, `result_status` pass/fail), its validity, who confirmed it (which locks it) and
the revision it replaced. Versioned and archivable. Reversible.
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

from app.db.rls import tenant_rls_sql

revision: str = "0358"
down_revision: str | None = "0433"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

TABLE = "origin_worksheets"


def upgrade() -> None:
    t = TABLE
    op.create_table(
        t,
        sa.Column("product_id", sa.Uuid(), nullable=False),
        sa.Column("agreement_code", sa.String(length=32), nullable=False),
        sa.Column("hs_code", sa.String(length=12), nullable=False),
        sa.Column("price_basis", sa.String(length=3), nullable=False),
        sa.Column("price_amount", sa.Numeric(precision=18, scale=4), nullable=False),
        sa.Column("price_currency", sa.String(length=3), nullable=False),
        sa.Column(
            "inputs",
            postgresql.JSONB(astext_type=sa.Text()),
            server_default=sa.text("'[]'::jsonb"),
            nullable=False,
        ),
        sa.Column("result", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column("result_status", sa.String(length=4), nullable=False),
        sa.Column("valid_from", sa.Date(), nullable=False),
        sa.Column("valid_to", sa.Date(), nullable=True),
        sa.Column("confirmed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("decided_by", sa.Uuid(), nullable=True),
        sa.Column("supersedes_id", sa.Uuid(), nullable=True),
        sa.Column("revision_no", sa.Integer(), nullable=False),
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
        sa.CheckConstraint("price_basis IN ('EXW', 'FOB')", name=op.f(f"ck_{t}_price_basis_valid")),
        sa.CheckConstraint(
            "result_status IN ('pass', 'fail')", name=op.f(f"ck_{t}_result_status_valid")
        ),
        sa.CheckConstraint("price_currency ~ '^[A-Z]{3}$'", name=op.f(f"ck_{t}_currency_format")),
        sa.CheckConstraint("price_amount > 0", name=op.f(f"ck_{t}_price_positive")),
        sa.CheckConstraint("hs_code ~ '^[0-9]{6,12}$'", name=op.f(f"ck_{t}_hs_code_digits")),
        sa.CheckConstraint("jsonb_typeof(inputs) = 'array'", name=op.f(f"ck_{t}_inputs_array")),
        sa.CheckConstraint(
            "valid_to IS NULL OR valid_to >= valid_from", name=op.f(f"ck_{t}_validity_order")
        ),
        sa.CheckConstraint("version >= 1", name=op.f(f"ck_{t}_version_positive")),
        sa.CheckConstraint("revision_no >= 1", name=op.f(f"ck_{t}_revision_positive")),
        sa.CheckConstraint(
            "(confirmed_at IS NULL) = (decided_by IS NULL)",
            name=op.f(f"ck_{t}_confirmed_has_decider"),
        ),
        sa.CheckConstraint(
            "confirmed_at IS NULL OR result_status = 'pass'",
            name=op.f(f"ck_{t}_confirmed_passes"),
        ),
        sa.CheckConstraint(
            "supersedes_id IS NULL OR supersedes_id <> id",
            name=op.f(f"ck_{t}_supersedes_not_self"),
        ),
        sa.ForeignKeyConstraint(
            ["product_id"],
            ["products.id"],
            name=op.f(f"fk_{t}_product_id_products"),
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["supersedes_id"],
            [f"{t}.id"],
            name=op.f(f"fk_{t}_supersedes_id_{t}"),
            ondelete="RESTRICT",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f(f"pk_{t}")),
    )
    op.create_index(op.f(f"ix_{t}_tenant_id"), t, ["tenant_id"])
    op.create_index(op.f(f"ix_{t}_supersedes_id"), t, ["supersedes_id"])
    op.create_index("ix_origin_worksheets_product", t, ["tenant_id", "product_id", "created_at"])
    for stmt in tenant_rls_sql(t):
        op.execute(stmt)


def downgrade() -> None:
    op.drop_index("ix_origin_worksheets_product", table_name=TABLE)
    op.drop_index(op.f(f"ix_{TABLE}_supersedes_id"), table_name=TABLE)
    op.drop_index(op.f(f"ix_{TABLE}_tenant_id"), table_name=TABLE)
    op.drop_table(TABLE)

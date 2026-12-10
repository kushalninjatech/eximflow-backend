"""product boms: bills of materials with revisions and their component lines

Revision ID: 0745
Revises: 0438
Create Date: 2026-12-10

Written by hand (#644, ADR 0730).

`down_revision` is "0701", not the "0612" the ticket named: "0612" was the head when the ticket
was written and the chain has moved on; one head on the branch (ADR 0006).

- `product_boms` (tenant table, forced RLS; not entity-scoped, ADR 0130): one row per revision of
  a product's BOM. One `active` revision per product (partial unique index); every replaced one
  is `superseded`, a removed one `retired`, both with `ended_at`.
- `product_bom_lines` (tenant table, forced RLS): the components of a revision, with quantity per
  one unit of the parent (NUMERIC(18,6)), unit as entered and scrap allowance in [0, 100).

The downgrade drops the lines, then the revisions.
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

from app.db.rls import tenant_rls_sql

revision: str = "0745"
down_revision: str | None = "0438"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

STATUSES = ("active", "superseded", "retired")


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


def _fk(table: str, column: str, target: str, ondelete: str) -> sa.ForeignKeyConstraint:
    return sa.ForeignKeyConstraint(
        [column], [f"{target}.id"], name=op.f(f"fk_{table}_{column}_{target}"), ondelete=ondelete
    )


def _ck(table: str, name: str, expr: str) -> sa.CheckConstraint:
    return sa.CheckConstraint(expr, name=op.f(f"ck_{table}_{name}"))


def upgrade() -> None:
    t = "product_boms"
    listed = ", ".join(f"'{s}'" for s in STATUSES)
    op.create_table(
        t,
        sa.Column("product_id", sa.Uuid(), nullable=False),
        sa.Column("revision", sa.Integer(), nullable=False),
        sa.Column("status", sa.String(length=16), nullable=False),
        sa.Column("note", sa.String(length=500), nullable=True),
        sa.Column("ended_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("tenant_id", sa.Uuid(), nullable=False),
        *_timestamps(),
        sa.Column("created_by", sa.Uuid(), nullable=True),
        sa.Column("updated_by", sa.Uuid(), nullable=True),
        _ck(t, "status_valid", f"status IN ({listed})"),
        _ck(t, "revision_positive", "revision >= 1"),
        _ck(t, "ended_when_not_active", "(status = 'active') = (ended_at IS NULL)"),
        _fk(t, "product_id", "products", "RESTRICT"),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_product_boms")),
        sa.UniqueConstraint("tenant_id", "product_id", "revision", name="uq_product_boms_revision"),
    )
    op.create_index(op.f("ix_product_boms_product_id"), t, ["product_id"])
    op.create_index(op.f("ix_product_boms_tenant_id"), t, ["tenant_id"])
    op.create_index(
        "uq_product_boms_active",
        t,
        ["tenant_id", "product_id"],
        unique=True,
        postgresql_where=sa.text("status = 'active'"),
    )

    t = "product_bom_lines"
    op.create_table(
        t,
        sa.Column("bom_id", sa.Uuid(), nullable=False),
        sa.Column("line_no", sa.Integer(), nullable=False),
        sa.Column("component_product_id", sa.Uuid(), nullable=False),
        sa.Column("quantity", sa.Numeric(precision=18, scale=6), nullable=False),
        sa.Column("unit", sa.String(length=8), nullable=False),
        sa.Column(
            "scrap_pct",
            sa.Numeric(precision=5, scale=2),
            server_default=sa.text("0"),
            nullable=False,
        ),
        sa.Column("note", sa.String(length=500), nullable=True),
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("tenant_id", sa.Uuid(), nullable=False),
        *_timestamps(),
        _ck(t, "line_no_positive", "line_no >= 1"),
        _ck(t, "quantity_positive", "quantity > 0"),
        _ck(t, "scrap_pct_range", "scrap_pct >= 0 AND scrap_pct < 100"),
        _fk(t, "bom_id", "product_boms", "CASCADE"),
        _fk(t, "component_product_id", "products", "RESTRICT"),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_product_bom_lines")),
        sa.UniqueConstraint("bom_id", "line_no", name="uq_product_bom_lines_line_no"),
        sa.UniqueConstraint(
            "bom_id", "component_product_id", name="uq_product_bom_lines_component"
        ),
    )
    op.create_index(op.f("ix_product_bom_lines_bom_id"), t, ["bom_id"])
    op.create_index(op.f("ix_product_bom_lines_component_product_id"), t, ["component_product_id"])
    op.create_index(op.f("ix_product_bom_lines_tenant_id"), t, ["tenant_id"])

    for table in ("product_boms", "product_bom_lines"):
        for statement in tenant_rls_sql(table):
            op.execute(statement)


def downgrade() -> None:
    op.drop_table("product_bom_lines")
    op.drop_table("product_boms")

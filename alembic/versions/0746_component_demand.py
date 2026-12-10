"""component demand: what confirmed sales lines need of BOM components, and PO line shares

Revision ID: 0746
Revises: 0732
Create Date: 2026-12-10

Written by hand (#674, ADR 0731).

`down_revision` is the live single head on the branch when this was written ("0733", re-chained by the orchestrator); the ticket
only asked that it come after #644's "0745", which it does (ADR 0006: one head).

- `component_demands` (tenant table, forced RLS, entity-scoped, ADR 0130): one row per confirmed
  sales line and component of the line's active BOM. The `set_entity_id` trigger takes the entity
  from the sales order (as `job_work_orders` does, migration 0530). Unique per line and
  component, so exploding twice adds nothing.
- `purchase_order_line_demands` (tenant table, forced RLS): the share of a purchase order line
  serving a demand row; cascades with the line, the order, the demand and the sales order.

The downgrade drops the shares, then the demand.
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

from app.db.rls import tenant_rls_sql

revision: str = "0746"
down_revision: str | None = "0733"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

REASONS = ("bom_revised", "bom_retired", "order_changed")
QUANTITY = sa.Numeric(precision=18, scale=4)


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
    t = "component_demands"
    listed = ", ".join(f"'{r}'" for r in REASONS)
    op.create_table(
        t,
        sa.Column("sales_order_id", sa.Uuid(), nullable=False),
        sa.Column("sales_order_line_id", sa.Uuid(), nullable=True),
        sa.Column("product_id", sa.Uuid(), nullable=False),
        sa.Column("component_product_id", sa.Uuid(), nullable=False),
        sa.Column("bom_id", sa.Uuid(), nullable=False),
        sa.Column("bom_revision", sa.Integer(), nullable=False),
        sa.Column("quantity_per_unit", sa.Numeric(precision=18, scale=6), nullable=False),
        sa.Column("scrap_pct", sa.Numeric(precision=5, scale=2), nullable=False),
        sa.Column("order_qty", QUANTITY, nullable=False),
        sa.Column("required_qty", QUANTITY, nullable=False),
        sa.Column("unit", sa.String(length=8), nullable=False),
        sa.Column("need_by", sa.Date(), nullable=True),
        sa.Column("lead_time_days", sa.Integer(), nullable=True),
        sa.Column("needs_review", sa.Boolean(), server_default=sa.text("false"), nullable=False),
        sa.Column("review_reason", sa.String(length=16), nullable=True),
        sa.Column("reviewed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("reviewed_by", sa.Uuid(), nullable=True),
        sa.Column("entity_id", sa.Uuid(), nullable=False),
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("tenant_id", sa.Uuid(), nullable=False),
        *_timestamps(),
        _ck(t, "review_reason_valid", f"review_reason IS NULL OR review_reason IN ({listed})"),
        _ck(t, "review_has_reason", "needs_review = (review_reason IS NOT NULL)"),
        _ck(t, "order_qty_non_negative", "order_qty >= 0"),
        _ck(t, "required_qty_non_negative", "required_qty >= 0"),
        _fk(t, "sales_order_id", "sales_orders", "CASCADE"),
        _fk(t, "sales_order_line_id", "sales_order_lines", "SET NULL"),
        _fk(t, "product_id", "products", "RESTRICT"),
        _fk(t, "component_product_id", "products", "RESTRICT"),
        _fk(t, "bom_id", "product_boms", "RESTRICT"),
        _fk(t, "entity_id", "legal_entities", "RESTRICT"),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_component_demands")),
        sa.UniqueConstraint(
            "tenant_id",
            "sales_order_line_id",
            "component_product_id",
            name="uq_component_demands_line_component",
        ),
    )
    for column in (
        "sales_order_id",
        "sales_order_line_id",
        "component_product_id",
        "entity_id",
        "tenant_id",
    ):
        op.create_index(op.f(f"ix_{t}_{column}"), t, [column])
    op.create_index(
        "ix_component_demands_open", t, ["tenant_id", "component_product_id", "need_by"]
    )
    # The entity of the sales order (ADR 0130 §2), as migration 0530 does for job work orders.
    op.execute(
        "CREATE TRIGGER trg_component_demands_entity BEFORE INSERT ON component_demands "
        "FOR EACH ROW EXECUTE FUNCTION set_entity_id('sales_orders', 'sales_order_id')"
    )

    t = "purchase_order_line_demands"
    op.create_table(
        t,
        sa.Column("purchase_order_id", sa.Uuid(), nullable=False),
        sa.Column("purchase_order_line_id", sa.Uuid(), nullable=False),
        sa.Column("component_demand_id", sa.Uuid(), nullable=False),
        sa.Column("sales_order_id", sa.Uuid(), nullable=False),
        sa.Column("quantity", QUANTITY, nullable=False),
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("tenant_id", sa.Uuid(), nullable=False),
        *_timestamps(),
        sa.Column("created_by", sa.Uuid(), nullable=True),
        sa.Column("updated_by", sa.Uuid(), nullable=True),
        _ck(t, "quantity_positive", "quantity > 0"),
        _fk(t, "purchase_order_id", "purchase_orders", "CASCADE"),
        _fk(t, "purchase_order_line_id", "purchase_order_lines", "CASCADE"),
        _fk(t, "component_demand_id", "component_demands", "CASCADE"),
        _fk(t, "sales_order_id", "sales_orders", "CASCADE"),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_purchase_order_line_demands")),
        sa.UniqueConstraint(
            "purchase_order_line_id",
            "component_demand_id",
            name="uq_purchase_order_line_demands_line_demand",
        ),
    )
    for column in (
        "purchase_order_id",
        "purchase_order_line_id",
        "component_demand_id",
        "sales_order_id",
        "tenant_id",
    ):
        op.create_index(op.f(f"ix_{t}_{column}"), t, [column])

    for table in ("component_demands", "purchase_order_line_demands"):
        for statement in tenant_rls_sql(table):
            op.execute(statement)


def downgrade() -> None:
    op.drop_table("purchase_order_line_demands")
    op.drop_table("component_demands")

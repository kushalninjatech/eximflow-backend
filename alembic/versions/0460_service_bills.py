"""service bills: vendor bills without a purchase order, cost lines and allocations

Revision ID: 0460
Revises: 0439
Create Date: 2026-12-03

ADR 0370. A vendor bill gains a `kind`: `goods` (ADR 0141, unchanged) or `service` (no purchase
order, no match; lines carry a cost category and are charged to shipments and sales orders).

- `vendor_bills`: + `kind` (existing rows backfill to `goods` through the server default);
  `purchase_order_id` drops NOT NULL with CHECKs that keep goods bills strict (a goods bill has a
  purchase order, a service bill none); `match_type`/`match_status` accept `none`/`not_applicable`
  only on service bills; service bills carry no freight, other charges or stated total.
- `vendor_bill_lines`: + `cost_category`, + `tax_amount` (0 on goods lines); the purchase-order
  line and product drop NOT NULL with `(purchase_order_line_id IS NULL) = (cost_category IS NOT
  NULL)` and `purchase_order_line_id IS NULL OR product_id IS NOT NULL`.
- New tenant table `vendor_bill_allocations` (forced RLS).

The downgrade refuses while any service bill exists (their lines can't become goods lines).
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

from app.db.rls import tenant_rls_sql

revision: str = "0460"
down_revision: str | None = "0439"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

MONEY = sa.Numeric(precision=18, scale=4)
CATEGORIES = (
    "freight",
    "customs_broker",
    "transport",
    "inspection",
    "bank_charges",
    "insurance",
    "port",
    "other",
)
MATCH_TYPES = ("two_way", "three_way")
MATCH_STATUSES = ("matched", "within_tolerance", "mismatch")
NEW_TABLE = "vendor_bill_allocations"
INDEXED = ("tenant_id", "vendor_bill_id", "vendor_bill_line_id", "shipment_id", "sales_order_id")

# (constraint suffix, expression) added by the upgrade, dropped by the downgrade.
BILL_CHECKS = (
    ("kind_valid", "kind IN ('goods', 'service')"),
    ("goods_has_order", "kind = 'service' OR purchase_order_id IS NOT NULL"),
    ("service_has_no_order", "kind = 'goods' OR purchase_order_id IS NULL"),
    ("kind_match_type", "(kind = 'service') = (match_type = 'none')"),
    ("kind_match_status", "(kind = 'service') = (match_status = 'not_applicable')"),
    (
        "service_no_charges",
        "kind = 'goods' OR (freight_amount = 0 AND other_charges_amount = 0"
        " AND stated_total_amount IS NULL)",
    ),
)
LINE_CHECKS = (
    (
        "cost_category_valid",
        "cost_category IS NULL OR cost_category IN ({})".format(
            ", ".join(f"'{c}'" for c in CATEGORIES)
        ),
    ),
    ("line_kind", "(purchase_order_line_id IS NULL) = (cost_category IS NOT NULL)"),
    ("goods_line_has_product", "purchase_order_line_id IS NULL OR product_id IS NOT NULL"),
    ("service_line_match", "(cost_category IS NOT NULL) = (match_status = 'not_applicable')"),
    ("tax_non_negative", "tax_amount >= 0"),
    ("goods_line_no_tax", "cost_category IS NOT NULL OR tax_amount = 0"),
)


def _in(values: Sequence[str]) -> str:
    return ", ".join(f"'{v}'" for v in values)


def _replace_check(table: str, name: str, expression: str) -> None:
    op.drop_constraint(op.f(f"ck_{table}_{name}"), table, type_="check")
    op.create_check_constraint(op.f(f"ck_{table}_{name}"), table, expression)


def upgrade() -> None:
    # ---------------------------------------------------------------- vendor_bills
    op.add_column(
        "vendor_bills",
        sa.Column("kind", sa.String(length=16), server_default=sa.text("'goods'"), nullable=False),
    )
    op.alter_column("vendor_bills", "purchase_order_id", existing_type=sa.Uuid(), nullable=True)
    _replace_check(
        "vendor_bills", "match_type_valid", f"match_type IN ({_in((*MATCH_TYPES, 'none'))})"
    )
    _replace_check(
        "vendor_bills",
        "match_status_valid",
        f"match_status IN ({_in((*MATCH_STATUSES, 'not_applicable'))})",
    )
    for name, expression in BILL_CHECKS:
        op.create_check_constraint(op.f(f"ck_vendor_bills_{name}"), "vendor_bills", expression)
    op.create_index(
        "ix_vendor_bills_kind", "vendor_bills", ["tenant_id", "kind", "created_at"], unique=False
    )

    # ---------------------------------------------------------------- vendor_bill_lines
    op.add_column(
        "vendor_bill_lines", sa.Column("cost_category", sa.String(length=24), nullable=True)
    )
    op.add_column(
        "vendor_bill_lines",
        sa.Column("tax_amount", MONEY, server_default=sa.text("0"), nullable=False),
    )
    op.alter_column(
        "vendor_bill_lines", "purchase_order_line_id", existing_type=sa.Uuid(), nullable=True
    )
    op.alter_column("vendor_bill_lines", "product_id", existing_type=sa.Uuid(), nullable=True)
    _replace_check(
        "vendor_bill_lines",
        "match_status_valid",
        f"match_status IN ({_in((*MATCH_STATUSES, 'not_applicable'))})",
    )
    for name, expression in LINE_CHECKS:
        op.create_check_constraint(
            op.f(f"ck_vendor_bill_lines_{name}"), "vendor_bill_lines", expression
        )

    # ---------------------------------------------------------------- vendor_bill_allocations
    op.create_table(
        NEW_TABLE,
        sa.Column("vendor_bill_id", sa.Uuid(), nullable=False),
        sa.Column("vendor_bill_line_id", sa.Uuid(), nullable=False),
        sa.Column("subject_type", sa.String(length=16), nullable=False),
        sa.Column("shipment_id", sa.Uuid(), nullable=True),
        sa.Column("sales_order_id", sa.Uuid(), nullable=True),
        sa.Column("amount", MONEY, nullable=False),
        sa.Column("note", sa.String(length=500), nullable=True),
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
        sa.CheckConstraint(
            "subject_type IN ('shipment', 'sales_order')",
            name=op.f("ck_vendor_bill_allocations_subject_type_valid"),
        ),
        sa.CheckConstraint(
            "(subject_type = 'shipment' AND shipment_id IS NOT NULL AND sales_order_id IS NULL)"
            " OR (subject_type = 'sales_order' AND sales_order_id IS NOT NULL"
            " AND shipment_id IS NULL)",
            name=op.f("ck_vendor_bill_allocations_one_subject"),
        ),
        sa.CheckConstraint("amount > 0", name=op.f("ck_vendor_bill_allocations_amount_positive")),
        sa.ForeignKeyConstraint(
            ["vendor_bill_id"],
            ["vendor_bills.id"],
            name=op.f("fk_vendor_bill_allocations_vendor_bill_id_vendor_bills"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["vendor_bill_line_id"],
            ["vendor_bill_lines.id"],
            name=op.f("fk_vendor_bill_allocations_vendor_bill_line_id_vendor_bill_lines"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["shipment_id"],
            ["shipments.id"],
            name=op.f("fk_vendor_bill_allocations_shipment_id_shipments"),
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["sales_order_id"],
            ["sales_orders.id"],
            name=op.f("fk_vendor_bill_allocations_sales_order_id_sales_orders"),
            ondelete="RESTRICT",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_vendor_bill_allocations")),
    )
    for column in INDEXED:
        op.create_index(op.f(f"ix_{NEW_TABLE}_{column}"), NEW_TABLE, [column], unique=False)
    for stmt in tenant_rls_sql(NEW_TABLE):
        op.execute(stmt)


def _service_bills() -> int:
    """Service bills in every workspace (the owner is subject to forced RLS: lift it briefly)."""
    op.execute("ALTER TABLE vendor_bills NO FORCE ROW LEVEL SECURITY")
    count = int(
        op.get_bind()
        .execute(sa.text("SELECT count(*) FROM vendor_bills WHERE kind = 'service'"))
        .scalar_one()
    )
    op.execute("ALTER TABLE vendor_bills FORCE ROW LEVEL SECURITY")
    return count


def downgrade() -> None:
    found = _service_bills()
    if found:
        raise RuntimeError(
            f"Migration 0460 can't be downgraded: {found} service bill(s) exist. Service bills "
            "have no purchase order and can't become goods bills; remove them first "
            "(archived ones count too)."
        )

    for column in INDEXED:
        op.drop_index(op.f(f"ix_{NEW_TABLE}_{column}"), table_name=NEW_TABLE)
    op.drop_table(NEW_TABLE)

    for name, _ in LINE_CHECKS:
        op.drop_constraint(op.f(f"ck_vendor_bill_lines_{name}"), "vendor_bill_lines", type_="check")
    _replace_check(
        "vendor_bill_lines", "match_status_valid", f"match_status IN ({_in(MATCH_STATUSES)})"
    )
    op.alter_column("vendor_bill_lines", "product_id", existing_type=sa.Uuid(), nullable=False)
    op.alter_column(
        "vendor_bill_lines", "purchase_order_line_id", existing_type=sa.Uuid(), nullable=False
    )
    op.drop_column("vendor_bill_lines", "tax_amount")
    op.drop_column("vendor_bill_lines", "cost_category")

    op.drop_index("ix_vendor_bills_kind", table_name="vendor_bills")
    for name, _ in BILL_CHECKS:
        op.drop_constraint(op.f(f"ck_vendor_bills_{name}"), "vendor_bills", type_="check")
    _replace_check("vendor_bills", "match_status_valid", f"match_status IN ({_in(MATCH_STATUSES)})")
    _replace_check("vendor_bills", "match_type_valid", f"match_type IN ({_in(MATCH_TYPES)})")
    op.alter_column("vendor_bills", "purchase_order_id", existing_type=sa.Uuid(), nullable=False)
    op.drop_column("vendor_bills", "kind")

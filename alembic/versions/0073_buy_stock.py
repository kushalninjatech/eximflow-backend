"""buy-stock: import purchase orders, goods receipts, lots and the stock ledger, allocations,
supplier bills matched 2-way/3-way, purchasing settings

Revision ID: 0073
Revises: 0057
Create Date: 2026-12-02

ADRs 0139-0141.

- New tenant tables (forced RLS): `goods_receipts`, `goods_receipt_lines`, `lots`,
  `lot_allocations`, `stock_movements`, `vendor_bills`, `vendor_bill_lines`,
  `purchasing_settings`.
- `purchase_orders`: origin/destination countries, ports, transport mode and the expected-duty
  placeholder (import purchase orders). `purchase_order_lines`: received, accepted and rejected
  quantities (backfilled to 0 by the server default).
- `location_id` on receipts and lots is a masters-ext `locations.id`: no foreign key until both
  branches are merged.
- Record subjects gain `goods_receipt`, `lot` and `vendor_bill` on comments, file links,
  interactions, outbound messages and message templates. The subject CHECKs are read and extended
  (not rewritten from a fixed list), so this migration composes with others that add subjects
  whatever order they are chained in; the downgrade removes only these three.
"""

from __future__ import annotations

import re
from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

from app.db.rls import tenant_rls_sql

revision: str = "0073"
down_revision: str | None = "0057"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

NEW_TABLES = (
    "purchasing_settings",
    "vendor_bills",
    "vendor_bill_lines",
    "goods_receipts",
    "goods_receipt_lines",
    "lots",
    "lot_allocations",
    "stock_movements",
)
NEW_SUBJECTS = ("goods_receipt", "lot", "vendor_bill")
SUBJECT_TABLES = ("comments", "file_links", "interactions", "outbound_messages")
# Tables whose subject is optional (migration 0053's message templates).
NULLABLE_SUBJECT_TABLES = ("message_templates",)

PO_CHECKS = {
    "transport_mode_valid": (
        "transport_mode IS NULL OR transport_mode IN ('sea', 'air', 'road', 'rail', 'multimodal')"
    ),
    "expected_duty_source_valid": (
        "expected_duty_source IS NULL OR expected_duty_source IN ('manual', 'declaration')"
    ),
    "origin_format": "origin_country IS NULL OR origin_country ~ '^[A-Z]{2}$'",
    "destination_format": "destination_country IS NULL OR destination_country ~ '^[A-Z]{2}$'",
    "port_of_loading_format": (
        "port_of_loading IS NULL OR port_of_loading ~ '^[A-Z]{2}[A-Z0-9]{3}$'"
    ),
    "port_of_discharge_format": (
        "port_of_discharge IS NULL OR port_of_discharge ~ '^[A-Z]{2}[A-Z0-9]{3}$'"
    ),
    "expected_duty_complete": (
        "(expected_duty_amount IS NULL) = (expected_duty_currency IS NULL)"
        " AND (expected_duty_amount IS NULL) = (expected_duty_source IS NULL)"
    ),
    "expected_duty_amount_non_negative": (
        "expected_duty_amount IS NULL OR expected_duty_amount >= 0"
    ),
    "expected_duty_currency_format": (
        "expected_duty_currency IS NULL OR expected_duty_currency ~ '^[A-Z]{3}$'"
    ),
}
PO_LINE_CHECKS = {
    "received_adds_up": (
        "accepted_qty >= 0 AND rejected_qty >= 0 AND received_qty = accepted_qty + rejected_qty"
    ),
}


def _unforced(table: str, *statements: str) -> None:
    op.execute(f"ALTER TABLE {table} NO FORCE ROW LEVEL SECURITY")
    for statement in statements:
        op.execute(statement)
    op.execute(f"ALTER TABLE {table} FORCE ROW LEVEL SECURITY")


def _subjects(table: str) -> list[str]:
    """The values the table's subject CHECK allows today, read from the catalog."""
    definition = (
        op.get_bind()
        .execute(
            sa.text(
                "SELECT pg_get_constraintdef(c.oid) FROM pg_constraint c"
                " WHERE c.conrelid = CAST(:table AS regclass) AND c.conname = :name"
            ),
            {"table": table, "name": f"ck_{table}_subject_type_valid"},
        )
        .scalar_one()
    )
    return list(dict.fromkeys(re.findall(r"'([a-z_]+)'", str(definition))))


def _set_subjects(table: str, values: Sequence[str]) -> None:
    name = f"ck_{table}_subject_type_valid"
    listed = ", ".join(f"'{v}'" for v in values)
    expr = f"subject_type IN ({listed})"
    if table in NULLABLE_SUBJECT_TABLES:
        expr = f"subject_type IS NULL OR {expr}"
    op.execute(f"ALTER TABLE {table} DROP CONSTRAINT {name}")
    op.execute(f"ALTER TABLE {table} ADD CONSTRAINT {name} CHECK ({expr})")


def upgrade() -> None:
    op.create_table(
        "purchasing_settings",
        sa.Column("quantity_tolerance_pct", sa.Numeric(precision=18, scale=4), nullable=False),
        sa.Column("price_tolerance_pct", sa.Numeric(precision=18, scale=4), nullable=False),
        sa.Column("amount_tolerance_pct", sa.Numeric(precision=18, scale=4), nullable=False),
        sa.Column("over_receipt_pct", sa.Numeric(precision=18, scale=4), nullable=False),
        sa.Column("default_match_type", sa.String(length=16), nullable=False),
        sa.Column("expiry_alert_days", sa.Integer(), nullable=False),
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
            "default_match_type IN ('two_way', 'three_way')",
            name=op.f("ck_purchasing_settings_default_match_type_valid"),
        ),
        sa.CheckConstraint(
            "expiry_alert_days >= 0 AND expiry_alert_days <= 365",
            name=op.f("ck_purchasing_settings_alert_days_range"),
        ),
        sa.CheckConstraint(
            "quantity_tolerance_pct >= 0 AND quantity_tolerance_pct <= 100 AND price_tolerance_pct >= 0 AND price_tolerance_pct <= 100 AND amount_tolerance_pct >= 0 AND amount_tolerance_pct <= 100 AND over_receipt_pct >= 0 AND over_receipt_pct <= 100",
            name=op.f("ck_purchasing_settings_percent_ranges"),
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_purchasing_settings")),
    )
    op.create_index(
        op.f("ix_purchasing_settings_tenant_id"), "purchasing_settings", ["tenant_id"], unique=False
    )
    op.create_index(
        "uq_purchasing_settings_tenant", "purchasing_settings", ["tenant_id"], unique=True
    )
    op.create_table(
        "vendor_bills",
        sa.Column("ref", sa.String(length=64), nullable=False),
        sa.Column("status", sa.String(length=16), nullable=False),
        sa.Column("supplier_id", sa.Uuid(), nullable=False),
        sa.Column("purchase_order_id", sa.Uuid(), nullable=False),
        sa.Column("supplier_bill_number", sa.String(length=100), nullable=False),
        sa.Column("supplier_bill_key", sa.String(length=100), nullable=False),
        sa.Column("bill_date", sa.Date(), nullable=False),
        sa.Column("due_date", sa.Date(), nullable=True),
        sa.Column("currency", sa.String(length=3), nullable=False),
        sa.Column("match_type", sa.String(length=16), nullable=False),
        sa.Column("match_status", sa.String(length=24), nullable=False),
        sa.Column("match_issues", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column("matched_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("subtotal_amount", sa.Numeric(precision=18, scale=4), nullable=False),
        sa.Column("freight_amount", sa.Numeric(precision=18, scale=4), nullable=False),
        sa.Column("other_charges_amount", sa.Numeric(precision=18, scale=4), nullable=False),
        sa.Column("tax_amount", sa.Numeric(precision=18, scale=4), nullable=False),
        sa.Column("total_amount", sa.Numeric(precision=18, scale=4), nullable=False),
        sa.Column("stated_total_amount", sa.Numeric(precision=18, scale=4), nullable=True),
        sa.Column("settled_amount", sa.Numeric(precision=18, scale=4), nullable=False),
        sa.Column("outstanding_amount", sa.Numeric(precision=18, scale=4), nullable=False),
        sa.Column("status_reason", sa.String(length=500), nullable=True),
        sa.Column("approved_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("approved_by", sa.Uuid(), nullable=True),
        sa.Column("approval_note", sa.String(length=500), nullable=True),
        sa.Column("notes", sa.Text(), nullable=True),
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
        sa.Column("archived_at", sa.DateTime(timezone=True), nullable=True),
        sa.CheckConstraint("currency ~ '^[A-Z]{3}$'", name=op.f("ck_vendor_bills_currency_format")),
        sa.CheckConstraint(
            "match_status IN ('matched', 'within_tolerance', 'mismatch')",
            name=op.f("ck_vendor_bills_match_status_valid"),
        ),
        sa.CheckConstraint(
            "match_type IN ('two_way', 'three_way')", name=op.f("ck_vendor_bills_match_type_valid")
        ),
        sa.CheckConstraint(
            "status <> 'cancelled' OR status_reason IS NOT NULL",
            name=op.f("ck_vendor_bills_cancel_has_reason"),
        ),
        sa.CheckConstraint(
            "status <> 'paid' OR outstanding_amount = 0",
            name=op.f("ck_vendor_bills_paid_is_settled"),
        ),
        sa.CheckConstraint(
            "status IN ('draft', 'approved', 'partially_paid', 'paid', 'cancelled')",
            name=op.f("ck_vendor_bills_status_valid"),
        ),
        sa.CheckConstraint(
            "status IN ('draft', 'cancelled') OR approved_at IS NOT NULL",
            name=op.f("ck_vendor_bills_approved_has_time"),
        ),
        sa.CheckConstraint(
            "due_date IS NULL OR due_date >= bill_date", name=op.f("ck_vendor_bills_due_after_bill")
        ),
        sa.CheckConstraint(
            "outstanding_amount = total_amount - settled_amount",
            name=op.f("ck_vendor_bills_outstanding_is_balance"),
        ),
        sa.CheckConstraint(
            "settled_amount >= 0 AND settled_amount <= total_amount",
            name=op.f("ck_vendor_bills_settled_range"),
        ),
        sa.CheckConstraint(
            "stated_total_amount IS NULL OR stated_total_amount >= 0",
            name=op.f("ck_vendor_bills_stated_non_negative"),
        ),
        sa.CheckConstraint(
            "subtotal_amount >= 0 AND freight_amount >= 0 AND other_charges_amount >= 0 AND tax_amount >= 0",
            name=op.f("ck_vendor_bills_amounts_non_negative"),
        ),
        sa.CheckConstraint(
            "total_amount = subtotal_amount + freight_amount + other_charges_amount + tax_amount",
            name=op.f("ck_vendor_bills_total_is_sum"),
        ),
        sa.ForeignKeyConstraint(
            ["purchase_order_id"],
            ["purchase_orders.id"],
            name=op.f("fk_vendor_bills_purchase_order_id_purchase_orders"),
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["supplier_id"],
            ["parties.id"],
            name=op.f("fk_vendor_bills_supplier_id_parties"),
            ondelete="RESTRICT",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_vendor_bills")),
        sa.UniqueConstraint("tenant_id", "ref", name="uq_vendor_bills_tenant_ref"),
    )
    op.create_index(
        "ix_vendor_bills_list", "vendor_bills", ["tenant_id", "status", "created_at"], unique=False
    )
    op.create_index(
        op.f("ix_vendor_bills_purchase_order_id"),
        "vendor_bills",
        ["purchase_order_id"],
        unique=False,
    )
    op.create_index(
        "ix_vendor_bills_ref_trgm",
        "vendor_bills",
        ["ref"],
        unique=False,
        postgresql_using="gin",
        postgresql_ops={"ref": "gin_trgm_ops"},
    )
    op.create_index(
        "ix_vendor_bills_supplier_bill_number_trgm",
        "vendor_bills",
        ["supplier_bill_number"],
        unique=False,
        postgresql_using="gin",
        postgresql_ops={"supplier_bill_number": "gin_trgm_ops"},
    )
    op.create_index(
        op.f("ix_vendor_bills_supplier_id"), "vendor_bills", ["supplier_id"], unique=False
    )
    op.create_index(op.f("ix_vendor_bills_tenant_id"), "vendor_bills", ["tenant_id"], unique=False)
    op.create_index(
        "uq_vendor_bills_supplier_number",
        "vendor_bills",
        ["tenant_id", "supplier_id", "supplier_bill_key"],
        unique=True,
        postgresql_where=sa.text("status <> 'cancelled' AND archived_at IS NULL"),
    )
    op.create_table(
        "vendor_bill_lines",
        sa.Column("vendor_bill_id", sa.Uuid(), nullable=False),
        sa.Column("line_no", sa.Integer(), nullable=False),
        sa.Column("purchase_order_line_id", sa.Uuid(), nullable=False),
        sa.Column("product_id", sa.Uuid(), nullable=False),
        sa.Column("description", sa.String(length=1000), nullable=False),
        sa.Column("quantity", sa.Numeric(precision=18, scale=4), nullable=False),
        sa.Column("unit", sa.String(length=8), nullable=False),
        sa.Column("unit_price", sa.Numeric(precision=18, scale=4), nullable=False),
        sa.Column("line_amount", sa.Numeric(precision=18, scale=4), nullable=False),
        sa.Column("po_quantity", sa.Numeric(precision=18, scale=4), nullable=True),
        sa.Column("expected_amount", sa.Numeric(precision=18, scale=4), nullable=True),
        sa.Column("match_status", sa.String(length=24), nullable=False),
        sa.Column("match_issues", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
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
        sa.CheckConstraint(
            "match_status IN ('matched', 'within_tolerance', 'mismatch')",
            name=op.f("ck_vendor_bill_lines_match_status_valid"),
        ),
        sa.CheckConstraint("line_no >= 1", name=op.f("ck_vendor_bill_lines_line_no_positive")),
        sa.CheckConstraint(
            "po_quantity IS NULL OR po_quantity > 0",
            name=op.f("ck_vendor_bill_lines_po_quantity_positive"),
        ),
        sa.CheckConstraint("quantity > 0", name=op.f("ck_vendor_bill_lines_quantity_positive")),
        sa.CheckConstraint(
            "unit_price >= 0 AND line_amount >= 0",
            name=op.f("ck_vendor_bill_lines_amounts_non_negative"),
        ),
        sa.ForeignKeyConstraint(
            ["product_id"],
            ["products.id"],
            name=op.f("fk_vendor_bill_lines_product_id_products"),
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["purchase_order_line_id"],
            ["purchase_order_lines.id"],
            name=op.f("fk_vendor_bill_lines_purchase_order_line_id_purchase_order_lines"),
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["vendor_bill_id"],
            ["vendor_bills.id"],
            name=op.f("fk_vendor_bill_lines_vendor_bill_id_vendor_bills"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_vendor_bill_lines")),
        sa.UniqueConstraint("vendor_bill_id", "line_no", name="uq_vendor_bill_lines_line_no"),
    )
    op.create_index(
        op.f("ix_vendor_bill_lines_product_id"), "vendor_bill_lines", ["product_id"], unique=False
    )
    op.create_index(
        op.f("ix_vendor_bill_lines_purchase_order_line_id"),
        "vendor_bill_lines",
        ["purchase_order_line_id"],
        unique=False,
    )
    op.create_index(
        op.f("ix_vendor_bill_lines_tenant_id"), "vendor_bill_lines", ["tenant_id"], unique=False
    )
    op.create_index(
        op.f("ix_vendor_bill_lines_vendor_bill_id"),
        "vendor_bill_lines",
        ["vendor_bill_id"],
        unique=False,
    )
    op.create_table(
        "goods_receipts",
        sa.Column("ref", sa.String(length=64), nullable=False),
        sa.Column("status", sa.String(length=16), nullable=False),
        sa.Column("purchase_order_id", sa.Uuid(), nullable=False),
        sa.Column("supplier_id", sa.Uuid(), nullable=False),
        sa.Column("received_on", sa.Date(), nullable=False),
        sa.Column("destination", sa.String(length=16), nullable=False),
        sa.Column("location_id", sa.Uuid(), nullable=True),
        sa.Column("location_label", sa.String(length=200), nullable=True),
        sa.Column("container_id", sa.Uuid(), nullable=True),
        sa.Column("delivery_reference", sa.String(length=100), nullable=True),
        sa.Column("notes", sa.Text(), nullable=True),
        sa.Column("reversed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("reversed_by", sa.Uuid(), nullable=True),
        sa.Column("reversal_reason", sa.String(length=500), nullable=True),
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
            "(destination = 'container') = (container_id IS NOT NULL)",
            name=op.f("ck_goods_receipts_container_destination"),
        ),
        sa.CheckConstraint(
            "(status = 'reversed') = (reversed_at IS NOT NULL AND reversal_reason IS NOT NULL)",
            name=op.f("ck_goods_receipts_reversal_has_reason"),
        ),
        sa.CheckConstraint(
            "destination <> 'warehouse' OR location_id IS NOT NULL",
            name=op.f("ck_goods_receipts_warehouse_location"),
        ),
        sa.CheckConstraint(
            "destination IN ('warehouse', 'container')",
            name=op.f("ck_goods_receipts_destination_valid"),
        ),
        sa.CheckConstraint(
            "status IN ('posted', 'reversed')", name=op.f("ck_goods_receipts_status_valid")
        ),
        sa.ForeignKeyConstraint(
            ["container_id"],
            ["containers.id"],
            name=op.f("fk_goods_receipts_container_id_containers"),
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["purchase_order_id"],
            ["purchase_orders.id"],
            name=op.f("fk_goods_receipts_purchase_order_id_purchase_orders"),
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["supplier_id"],
            ["parties.id"],
            name=op.f("fk_goods_receipts_supplier_id_parties"),
            ondelete="RESTRICT",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_goods_receipts")),
        sa.UniqueConstraint("tenant_id", "ref", name="uq_goods_receipts_tenant_ref"),
    )
    op.create_index(
        op.f("ix_goods_receipts_container_id"), "goods_receipts", ["container_id"], unique=False
    )
    op.create_index(
        "ix_goods_receipts_list", "goods_receipts", ["tenant_id", "received_on", "id"], unique=False
    )
    op.create_index(
        op.f("ix_goods_receipts_location_id"), "goods_receipts", ["location_id"], unique=False
    )
    op.create_index(
        op.f("ix_goods_receipts_purchase_order_id"),
        "goods_receipts",
        ["purchase_order_id"],
        unique=False,
    )
    op.create_index(
        "ix_goods_receipts_ref_trgm",
        "goods_receipts",
        ["ref"],
        unique=False,
        postgresql_using="gin",
        postgresql_ops={"ref": "gin_trgm_ops"},
    )
    op.create_index(
        op.f("ix_goods_receipts_supplier_id"), "goods_receipts", ["supplier_id"], unique=False
    )
    op.create_index(
        op.f("ix_goods_receipts_tenant_id"), "goods_receipts", ["tenant_id"], unique=False
    )
    op.create_table(
        "goods_receipt_lines",
        sa.Column("goods_receipt_id", sa.Uuid(), nullable=False),
        sa.Column("line_no", sa.Integer(), nullable=False),
        sa.Column("purchase_order_line_id", sa.Uuid(), nullable=False),
        sa.Column("product_id", sa.Uuid(), nullable=False),
        sa.Column("unit", sa.String(length=8), nullable=False),
        sa.Column("received_qty", sa.Numeric(precision=18, scale=4), nullable=False),
        sa.Column("accepted_qty", sa.Numeric(precision=18, scale=4), nullable=False),
        sa.Column("rejected_qty", sa.Numeric(precision=18, scale=4), nullable=False),
        sa.Column("po_unit", sa.String(length=8), nullable=False),
        sa.Column("po_received_qty", sa.Numeric(precision=18, scale=4), nullable=False),
        sa.Column("po_accepted_qty", sa.Numeric(precision=18, scale=4), nullable=False),
        sa.Column("po_rejected_qty", sa.Numeric(precision=18, scale=4), nullable=False),
        sa.Column("rejection_reason", sa.String(length=500), nullable=True),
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
        sa.CheckConstraint("line_no >= 1", name=op.f("ck_goods_receipt_lines_line_no_positive")),
        sa.CheckConstraint(
            "po_received_qty > 0 AND po_accepted_qty >= 0 AND po_rejected_qty >= 0 AND po_received_qty = po_accepted_qty + po_rejected_qty",
            name=op.f("ck_goods_receipt_lines_po_quantities_add_up"),
        ),
        sa.CheckConstraint(
            "received_qty > 0 AND accepted_qty >= 0 AND rejected_qty >= 0 AND received_qty = accepted_qty + rejected_qty",
            name=op.f("ck_goods_receipt_lines_quantities_add_up"),
        ),
        sa.CheckConstraint(
            "rejected_qty = 0 OR rejection_reason IS NOT NULL",
            name=op.f("ck_goods_receipt_lines_rejection_has_reason"),
        ),
        sa.ForeignKeyConstraint(
            ["goods_receipt_id"],
            ["goods_receipts.id"],
            name=op.f("fk_goods_receipt_lines_goods_receipt_id_goods_receipts"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["product_id"],
            ["products.id"],
            name=op.f("fk_goods_receipt_lines_product_id_products"),
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["purchase_order_line_id"],
            ["purchase_order_lines.id"],
            name=op.f("fk_goods_receipt_lines_purchase_order_line_id_purchase_order_lines"),
            ondelete="RESTRICT",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_goods_receipt_lines")),
        sa.UniqueConstraint("goods_receipt_id", "line_no", name="uq_goods_receipt_lines_line_no"),
    )
    op.create_index(
        op.f("ix_goods_receipt_lines_goods_receipt_id"),
        "goods_receipt_lines",
        ["goods_receipt_id"],
        unique=False,
    )
    op.create_index(
        op.f("ix_goods_receipt_lines_product_id"),
        "goods_receipt_lines",
        ["product_id"],
        unique=False,
    )
    op.create_index(
        op.f("ix_goods_receipt_lines_purchase_order_line_id"),
        "goods_receipt_lines",
        ["purchase_order_line_id"],
        unique=False,
    )
    op.create_index(
        op.f("ix_goods_receipt_lines_tenant_id"), "goods_receipt_lines", ["tenant_id"], unique=False
    )
    op.create_table(
        "lots",
        sa.Column("ref", sa.String(length=64), nullable=False),
        sa.Column("product_id", sa.Uuid(), nullable=False),
        sa.Column("unit", sa.String(length=8), nullable=False),
        sa.Column("status", sa.String(length=16), nullable=False),
        sa.Column("hold_reason", sa.String(length=500), nullable=True),
        sa.Column("source", sa.String(length=16), nullable=False),
        sa.Column("batch_number", sa.String(length=100), nullable=True),
        sa.Column("manufactured_on", sa.Date(), nullable=True),
        sa.Column("expires_on", sa.Date(), nullable=True),
        sa.Column(
            "expiry_sort",
            sa.Date(),
            sa.Computed("COALESCE(expires_on, DATE '9999-12-31')", persisted=True),
            nullable=False,
        ),
        sa.Column("origin_country", sa.String(length=2), nullable=True),
        sa.Column("supplier_id", sa.Uuid(), nullable=True),
        sa.Column("goods_receipt_id", sa.Uuid(), nullable=True),
        sa.Column("goods_receipt_line_id", sa.Uuid(), nullable=True),
        sa.Column("purchase_order_line_id", sa.Uuid(), nullable=True),
        sa.Column("destination", sa.String(length=16), nullable=False),
        sa.Column("location_id", sa.Uuid(), nullable=True),
        sa.Column("location_label", sa.String(length=200), nullable=True),
        sa.Column("container_id", sa.Uuid(), nullable=True),
        sa.Column(
            "place_id",
            sa.Uuid(),
            sa.Computed("COALESCE(container_id, location_id)", persisted=True),
            nullable=False,
        ),
        sa.Column("received_qty", sa.Numeric(precision=18, scale=4), nullable=False),
        sa.Column("on_hand_qty", sa.Numeric(precision=18, scale=4), nullable=False),
        sa.Column("allocated_qty", sa.Numeric(precision=18, scale=4), nullable=False),
        sa.Column("unit_cost", sa.Numeric(precision=18, scale=4), nullable=True),
        sa.Column("cost_currency", sa.String(length=3), nullable=True),
        sa.Column("notes", sa.Text(), nullable=True),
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
            "(destination = 'container') = (container_id IS NOT NULL)",
            name=op.f("ck_lots_container_destination"),
        ),
        sa.CheckConstraint(
            "(source = 'receipt') = (goods_receipt_id IS NOT NULL)",
            name=op.f("ck_lots_receipt_source"),
        ),
        sa.CheckConstraint(
            "cost_currency IS NULL OR cost_currency ~ '^[A-Z]{3}$'",
            name=op.f("ck_lots_cost_currency_format"),
        ),
        sa.CheckConstraint(
            "destination <> 'warehouse' OR location_id IS NOT NULL",
            name=op.f("ck_lots_warehouse_location"),
        ),
        sa.CheckConstraint(
            "destination IN ('warehouse', 'container')", name=op.f("ck_lots_destination_valid")
        ),
        sa.CheckConstraint(
            "origin_country IS NULL OR origin_country ~ '^[A-Z]{2}$'",
            name=op.f("ck_lots_origin_format"),
        ),
        sa.CheckConstraint("source IN ('receipt', 'opening')", name=op.f("ck_lots_source_valid")),
        sa.CheckConstraint(
            "status <> 'on_hold' OR hold_reason IS NOT NULL", name=op.f("ck_lots_hold_has_reason")
        ),
        sa.CheckConstraint(
            "status <> 'reversed' OR (on_hand_qty = 0 AND allocated_qty = 0)",
            name=op.f("ck_lots_reversed_is_empty"),
        ),
        sa.CheckConstraint(
            "status IN ('available', 'on_hold', 'reversed')", name=op.f("ck_lots_status_valid")
        ),
        sa.CheckConstraint(
            "(unit_cost IS NULL) = (cost_currency IS NULL)", name=op.f("ck_lots_cost_has_currency")
        ),
        sa.CheckConstraint(
            "allocated_qty >= 0 AND allocated_qty <= on_hand_qty",
            name=op.f("ck_lots_allocated_range"),
        ),
        sa.CheckConstraint(
            "manufactured_on IS NULL OR expires_on IS NULL OR manufactured_on <= expires_on",
            name=op.f("ck_lots_dates_in_order"),
        ),
        sa.CheckConstraint("on_hand_qty >= 0", name=op.f("ck_lots_on_hand_not_negative")),
        sa.CheckConstraint("received_qty >= 0", name=op.f("ck_lots_received_not_negative")),
        sa.CheckConstraint(
            "unit_cost IS NULL OR unit_cost >= 0", name=op.f("ck_lots_unit_cost_non_negative")
        ),
        sa.ForeignKeyConstraint(
            ["container_id"],
            ["containers.id"],
            name=op.f("fk_lots_container_id_containers"),
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["goods_receipt_id"],
            ["goods_receipts.id"],
            name=op.f("fk_lots_goods_receipt_id_goods_receipts"),
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["goods_receipt_line_id"],
            ["goods_receipt_lines.id"],
            name=op.f("fk_lots_goods_receipt_line_id_goods_receipt_lines"),
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["product_id"],
            ["products.id"],
            name=op.f("fk_lots_product_id_products"),
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["purchase_order_line_id"],
            ["purchase_order_lines.id"],
            name=op.f("fk_lots_purchase_order_line_id_purchase_order_lines"),
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["supplier_id"],
            ["parties.id"],
            name=op.f("fk_lots_supplier_id_parties"),
            ondelete="RESTRICT",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_lots")),
        sa.UniqueConstraint("tenant_id", "ref", name="uq_lots_tenant_ref"),
    )
    op.create_index(
        "ix_lots_batch_number_trgm",
        "lots",
        ["batch_number"],
        unique=False,
        postgresql_using="gin",
        postgresql_ops={"batch_number": "gin_trgm_ops"},
    )
    op.create_index("ix_lots_expiry", "lots", ["tenant_id", "expiry_sort", "id"], unique=False)
    op.create_index(
        "ix_lots_fefo", "lots", ["tenant_id", "product_id", "expiry_sort", "id"], unique=False
    )
    op.create_index(op.f("ix_lots_goods_receipt_id"), "lots", ["goods_receipt_id"], unique=False)
    op.create_index(
        op.f("ix_lots_goods_receipt_line_id"), "lots", ["goods_receipt_line_id"], unique=False
    )
    op.create_index("ix_lots_place", "lots", ["tenant_id", "place_id"], unique=False)
    op.create_index(op.f("ix_lots_product_id"), "lots", ["product_id"], unique=False)
    op.create_index(
        op.f("ix_lots_purchase_order_line_id"), "lots", ["purchase_order_line_id"], unique=False
    )
    op.create_index(
        "ix_lots_ref_trgm",
        "lots",
        ["ref"],
        unique=False,
        postgresql_using="gin",
        postgresql_ops={"ref": "gin_trgm_ops"},
    )
    op.create_index(op.f("ix_lots_supplier_id"), "lots", ["supplier_id"], unique=False)
    op.create_index(op.f("ix_lots_tenant_id"), "lots", ["tenant_id"], unique=False)
    op.create_table(
        "lot_allocations",
        sa.Column("lot_id", sa.Uuid(), nullable=False),
        sa.Column("product_id", sa.Uuid(), nullable=False),
        sa.Column("target", sa.String(length=24), nullable=False),
        sa.Column("sales_order_id", sa.Uuid(), nullable=True),
        sa.Column("sales_order_line_id", sa.Uuid(), nullable=True),
        sa.Column("shipment_id", sa.Uuid(), nullable=True),
        sa.Column("shipment_line_id", sa.Uuid(), nullable=True),
        sa.Column("target_ref", sa.String(length=120), nullable=False),
        sa.Column("quantity", sa.Numeric(precision=18, scale=4), nullable=False),
        sa.Column("issued_qty", sa.Numeric(precision=18, scale=4), nullable=False),
        sa.Column("entered_qty", sa.Numeric(precision=18, scale=4), nullable=False),
        sa.Column("entered_unit", sa.String(length=8), nullable=False),
        sa.Column("status", sa.String(length=16), nullable=False),
        sa.Column("note", sa.String(length=500), nullable=True),
        sa.Column("released_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("released_by", sa.Uuid(), nullable=True),
        sa.Column("release_reason", sa.String(length=500), nullable=True),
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
            "(status = 'released') = (released_at IS NOT NULL)",
            name=op.f("ck_lot_allocations_release_has_time"),
        ),
        sa.CheckConstraint(
            "status <> 'consumed' OR issued_qty = quantity",
            name=op.f("ck_lot_allocations_consumed_is_issued"),
        ),
        sa.CheckConstraint(
            "status IN ('active', 'released', 'consumed')",
            name=op.f("ck_lot_allocations_status_valid"),
        ),
        sa.CheckConstraint(
            "target <> 'sales_order_line' OR (shipment_line_id IS NULL AND shipment_id IS NULL)",
            name=op.f("ck_lot_allocations_order_target"),
        ),
        sa.CheckConstraint(
            "target <> 'shipment_line' OR (sales_order_line_id IS NULL AND sales_order_id IS NULL)",
            name=op.f("ck_lot_allocations_shipment_target"),
        ),
        sa.CheckConstraint(
            "target IN ('sales_order_line', 'shipment_line')",
            name=op.f("ck_lot_allocations_target_valid"),
        ),
        sa.CheckConstraint("entered_qty > 0", name=op.f("ck_lot_allocations_entered_positive")),
        sa.CheckConstraint(
            "issued_qty >= 0 AND issued_qty <= quantity",
            name=op.f("ck_lot_allocations_issued_range"),
        ),
        sa.CheckConstraint("quantity > 0", name=op.f("ck_lot_allocations_quantity_positive")),
        sa.ForeignKeyConstraint(
            ["lot_id"],
            ["lots.id"],
            name=op.f("fk_lot_allocations_lot_id_lots"),
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["product_id"],
            ["products.id"],
            name=op.f("fk_lot_allocations_product_id_products"),
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["sales_order_id"],
            ["sales_orders.id"],
            name=op.f("fk_lot_allocations_sales_order_id_sales_orders"),
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["sales_order_line_id"],
            ["sales_order_lines.id"],
            name=op.f("fk_lot_allocations_sales_order_line_id_sales_order_lines"),
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["shipment_id"],
            ["shipments.id"],
            name=op.f("fk_lot_allocations_shipment_id_shipments"),
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["shipment_line_id"],
            ["shipment_lines.id"],
            name=op.f("fk_lot_allocations_shipment_line_id_shipment_lines"),
            ondelete="SET NULL",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_lot_allocations")),
    )
    op.create_index(
        "ix_lot_allocations_lot",
        "lot_allocations",
        ["tenant_id", "lot_id", "created_at"],
        unique=False,
    )
    op.create_index(
        op.f("ix_lot_allocations_sales_order_id"),
        "lot_allocations",
        ["sales_order_id"],
        unique=False,
    )
    op.create_index(
        op.f("ix_lot_allocations_sales_order_line_id"),
        "lot_allocations",
        ["sales_order_line_id"],
        unique=False,
    )
    op.create_index(
        op.f("ix_lot_allocations_shipment_id"), "lot_allocations", ["shipment_id"], unique=False
    )
    op.create_index(
        op.f("ix_lot_allocations_shipment_line_id"),
        "lot_allocations",
        ["shipment_line_id"],
        unique=False,
    )
    op.create_index(
        op.f("ix_lot_allocations_tenant_id"), "lot_allocations", ["tenant_id"], unique=False
    )
    op.create_table(
        "stock_movements",
        sa.Column("lot_id", sa.Uuid(), nullable=False),
        sa.Column("product_id", sa.Uuid(), nullable=False),
        sa.Column("kind", sa.String(length=24), nullable=False),
        sa.Column("quantity", sa.Numeric(precision=18, scale=4), nullable=False),
        sa.Column("unit", sa.String(length=8), nullable=False),
        sa.Column("balance_after", sa.Numeric(precision=18, scale=4), nullable=False),
        sa.Column("occurred_on", sa.Date(), nullable=False),
        sa.Column("reason", sa.String(length=500), nullable=True),
        sa.Column("reference", sa.String(length=120), nullable=True),
        sa.Column("goods_receipt_id", sa.Uuid(), nullable=True),
        sa.Column("allocation_id", sa.Uuid(), nullable=True),
        sa.Column("created_by", sa.Uuid(), nullable=True),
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
        sa.CheckConstraint(
            "kind IN ('receipt', 'receipt_reversal', 'opening', 'issue', 'adjustment', 'write_off')",
            name=op.f("ck_stock_movements_kind_valid"),
        ),
        sa.CheckConstraint(
            "balance_after >= 0", name=op.f("ck_stock_movements_balance_not_negative")
        ),
        sa.CheckConstraint("quantity <> 0", name=op.f("ck_stock_movements_quantity_not_zero")),
        sa.ForeignKeyConstraint(
            ["allocation_id"],
            ["lot_allocations.id"],
            name=op.f("fk_stock_movements_allocation_id_lot_allocations"),
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["goods_receipt_id"],
            ["goods_receipts.id"],
            name=op.f("fk_stock_movements_goods_receipt_id_goods_receipts"),
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["lot_id"],
            ["lots.id"],
            name=op.f("fk_stock_movements_lot_id_lots"),
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["product_id"],
            ["products.id"],
            name=op.f("fk_stock_movements_product_id_products"),
            ondelete="RESTRICT",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_stock_movements")),
    )
    op.create_index(
        op.f("ix_stock_movements_allocation_id"), "stock_movements", ["allocation_id"], unique=False
    )
    op.create_index(
        op.f("ix_stock_movements_goods_receipt_id"),
        "stock_movements",
        ["goods_receipt_id"],
        unique=False,
    )
    op.create_index(
        "ix_stock_movements_lot",
        "stock_movements",
        ["tenant_id", "lot_id", "created_at", "id"],
        unique=False,
    )
    op.create_index(
        op.f("ix_stock_movements_product_id"), "stock_movements", ["product_id"], unique=False
    )
    op.create_index(
        op.f("ix_stock_movements_tenant_id"), "stock_movements", ["tenant_id"], unique=False
    )
    op.add_column(
        "purchase_order_lines",
        sa.Column(
            "received_qty",
            sa.Numeric(precision=18, scale=4),
            server_default=sa.text("0"),
            nullable=False,
        ),
    )
    op.add_column(
        "purchase_order_lines",
        sa.Column(
            "accepted_qty",
            sa.Numeric(precision=18, scale=4),
            server_default=sa.text("0"),
            nullable=False,
        ),
    )
    op.add_column(
        "purchase_order_lines",
        sa.Column(
            "rejected_qty",
            sa.Numeric(precision=18, scale=4),
            server_default=sa.text("0"),
            nullable=False,
        ),
    )
    op.add_column(
        "purchase_orders", sa.Column("origin_country", sa.String(length=2), nullable=True)
    )
    op.add_column(
        "purchase_orders", sa.Column("destination_country", sa.String(length=2), nullable=True)
    )
    op.add_column(
        "purchase_orders", sa.Column("port_of_loading", sa.String(length=5), nullable=True)
    )
    op.add_column(
        "purchase_orders", sa.Column("port_of_discharge", sa.String(length=5), nullable=True)
    )
    op.add_column(
        "purchase_orders", sa.Column("transport_mode", sa.String(length=16), nullable=True)
    )
    op.add_column(
        "purchase_orders",
        sa.Column("expected_duty_amount", sa.Numeric(precision=18, scale=4), nullable=True),
    )
    op.add_column(
        "purchase_orders", sa.Column("expected_duty_currency", sa.String(length=3), nullable=True)
    )
    op.add_column(
        "purchase_orders", sa.Column("expected_duty_source", sa.String(length=16), nullable=True)
    )
    op.add_column(
        "purchase_orders", sa.Column("expected_duty_note", sa.String(length=500), nullable=True)
    )

    for name, expression in PO_CHECKS.items():
        op.create_check_constraint(
            op.f(f"ck_purchase_orders_{name}"), "purchase_orders", expression
        )
    for name, expression in PO_LINE_CHECKS.items():
        op.create_check_constraint(
            op.f(f"ck_purchase_order_lines_{name}"), "purchase_order_lines", expression
        )

    for table in NEW_TABLES:
        for stmt in tenant_rls_sql(table):
            op.execute(stmt)

    for table in (*SUBJECT_TABLES, *NULLABLE_SUBJECT_TABLES):
        current = _subjects(table)
        _set_subjects(table, [*current, *(s for s in NEW_SUBJECTS if s not in current)])


def downgrade() -> None:
    subjects = ", ".join(f"'{s}'" for s in NEW_SUBJECTS)
    for table in (*SUBJECT_TABLES, *NULLABLE_SUBJECT_TABLES):
        _unforced(table, f"DELETE FROM {table} WHERE subject_type IN ({subjects})")
        _set_subjects(table, [s for s in _subjects(table) if s not in NEW_SUBJECTS])
    _unforced("tasks", f"DELETE FROM tasks WHERE record_type IN ({subjects})")

    for name in PO_LINE_CHECKS:
        op.drop_constraint(
            op.f(f"ck_purchase_order_lines_{name}"), "purchase_order_lines", type_="check"
        )
    for name in PO_CHECKS:
        op.drop_constraint(op.f(f"ck_purchase_orders_{name}"), "purchase_orders", type_="check")
    op.drop_column("purchase_orders", "expected_duty_note")
    op.drop_column("purchase_orders", "expected_duty_source")
    op.drop_column("purchase_orders", "expected_duty_currency")
    op.drop_column("purchase_orders", "expected_duty_amount")
    op.drop_column("purchase_orders", "transport_mode")
    op.drop_column("purchase_orders", "port_of_discharge")
    op.drop_column("purchase_orders", "port_of_loading")
    op.drop_column("purchase_orders", "destination_country")
    op.drop_column("purchase_orders", "origin_country")
    op.drop_column("purchase_order_lines", "rejected_qty")
    op.drop_column("purchase_order_lines", "accepted_qty")
    op.drop_column("purchase_order_lines", "received_qty")
    op.drop_index(op.f("ix_stock_movements_tenant_id"), table_name="stock_movements")
    op.drop_index(op.f("ix_stock_movements_product_id"), table_name="stock_movements")
    op.drop_index("ix_stock_movements_lot", table_name="stock_movements")
    op.drop_index(op.f("ix_stock_movements_goods_receipt_id"), table_name="stock_movements")
    op.drop_index(op.f("ix_stock_movements_allocation_id"), table_name="stock_movements")
    op.drop_table("stock_movements")
    op.drop_index(op.f("ix_lot_allocations_tenant_id"), table_name="lot_allocations")
    op.drop_index(op.f("ix_lot_allocations_shipment_line_id"), table_name="lot_allocations")
    op.drop_index(op.f("ix_lot_allocations_shipment_id"), table_name="lot_allocations")
    op.drop_index(op.f("ix_lot_allocations_sales_order_line_id"), table_name="lot_allocations")
    op.drop_index(op.f("ix_lot_allocations_sales_order_id"), table_name="lot_allocations")
    op.drop_index("ix_lot_allocations_lot", table_name="lot_allocations")
    op.drop_table("lot_allocations")
    op.drop_index(op.f("ix_lots_tenant_id"), table_name="lots")
    op.drop_index(op.f("ix_lots_supplier_id"), table_name="lots")
    op.drop_index(
        "ix_lots_ref_trgm",
        table_name="lots",
        postgresql_using="gin",
        postgresql_ops={"ref": "gin_trgm_ops"},
    )
    op.drop_index(op.f("ix_lots_purchase_order_line_id"), table_name="lots")
    op.drop_index(op.f("ix_lots_product_id"), table_name="lots")
    op.drop_index("ix_lots_place", table_name="lots")
    op.drop_index(op.f("ix_lots_goods_receipt_line_id"), table_name="lots")
    op.drop_index(op.f("ix_lots_goods_receipt_id"), table_name="lots")
    op.drop_index("ix_lots_fefo", table_name="lots")
    op.drop_index("ix_lots_expiry", table_name="lots")
    op.drop_index(
        "ix_lots_batch_number_trgm",
        table_name="lots",
        postgresql_using="gin",
        postgresql_ops={"batch_number": "gin_trgm_ops"},
    )
    op.drop_table("lots")
    op.drop_index(op.f("ix_goods_receipt_lines_tenant_id"), table_name="goods_receipt_lines")
    op.drop_index(
        op.f("ix_goods_receipt_lines_purchase_order_line_id"), table_name="goods_receipt_lines"
    )
    op.drop_index(op.f("ix_goods_receipt_lines_product_id"), table_name="goods_receipt_lines")
    op.drop_index(op.f("ix_goods_receipt_lines_goods_receipt_id"), table_name="goods_receipt_lines")
    op.drop_table("goods_receipt_lines")
    op.drop_index(op.f("ix_goods_receipts_tenant_id"), table_name="goods_receipts")
    op.drop_index(op.f("ix_goods_receipts_supplier_id"), table_name="goods_receipts")
    op.drop_index(
        "ix_goods_receipts_ref_trgm",
        table_name="goods_receipts",
        postgresql_using="gin",
        postgresql_ops={"ref": "gin_trgm_ops"},
    )
    op.drop_index(op.f("ix_goods_receipts_purchase_order_id"), table_name="goods_receipts")
    op.drop_index(op.f("ix_goods_receipts_location_id"), table_name="goods_receipts")
    op.drop_index("ix_goods_receipts_list", table_name="goods_receipts")
    op.drop_index(op.f("ix_goods_receipts_container_id"), table_name="goods_receipts")
    op.drop_table("goods_receipts")
    op.drop_index(op.f("ix_vendor_bill_lines_vendor_bill_id"), table_name="vendor_bill_lines")
    op.drop_index(op.f("ix_vendor_bill_lines_tenant_id"), table_name="vendor_bill_lines")
    op.drop_index(
        op.f("ix_vendor_bill_lines_purchase_order_line_id"), table_name="vendor_bill_lines"
    )
    op.drop_index(op.f("ix_vendor_bill_lines_product_id"), table_name="vendor_bill_lines")
    op.drop_table("vendor_bill_lines")
    op.drop_index(
        "uq_vendor_bills_supplier_number",
        table_name="vendor_bills",
        postgresql_where=sa.text("status <> 'cancelled' AND archived_at IS NULL"),
    )
    op.drop_index(op.f("ix_vendor_bills_tenant_id"), table_name="vendor_bills")
    op.drop_index(op.f("ix_vendor_bills_supplier_id"), table_name="vendor_bills")
    op.drop_index(
        "ix_vendor_bills_supplier_bill_number_trgm",
        table_name="vendor_bills",
        postgresql_using="gin",
        postgresql_ops={"supplier_bill_number": "gin_trgm_ops"},
    )
    op.drop_index(
        "ix_vendor_bills_ref_trgm",
        table_name="vendor_bills",
        postgresql_using="gin",
        postgresql_ops={"ref": "gin_trgm_ops"},
    )
    op.drop_index(op.f("ix_vendor_bills_purchase_order_id"), table_name="vendor_bills")
    op.drop_index("ix_vendor_bills_list", table_name="vendor_bills")
    op.drop_table("vendor_bills")
    op.drop_index("uq_purchasing_settings_tenant", table_name="purchasing_settings")
    op.drop_index(op.f("ix_purchasing_settings_tenant_id"), table_name="purchasing_settings")
    op.drop_table("purchasing_settings")

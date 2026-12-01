"""orders: requirements (RFQs), quotations, sales orders / proforma invoices, purchase orders

Revision ID: 0011
Revises: 0004
Create Date: 2026-12-01

Every table is tenant-scoped with forced RLS (ADR 0006). Value sets are CHECK constraints mirroring
`app/core/order_constants.py`. Money is NUMERIC(18,4) in the header currency (ADR 0023).
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

from app.db.rls import tenant_rls_sql

revision: str = "0011"
down_revision: str | None = "0004"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

# Children after parents; dropped in reverse.
TENANT_TABLES = (
    "requirements",
    "requirement_lines",
    "quotations",
    "quotation_lines",
    "sales_orders",
    "sales_order_lines",
    "purchase_orders",
    "purchase_order_lines",
)


def upgrade() -> None:
    op.create_table(
        "requirements",
        sa.Column("customer_id", sa.Uuid(), nullable=True),
        sa.Column("source_channel", sa.String(length=16), nullable=False),
        sa.Column("source_message_id", sa.Uuid(), nullable=True),
        sa.Column("received_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("delivery_from", sa.Date(), nullable=True),
        sa.Column("delivery_to", sa.Date(), nullable=True),
        sa.Column("documents_requested", postgresql.ARRAY(sa.String(length=200)), nullable=False),
        sa.Column("destination_country", sa.String(length=2), nullable=True),
        sa.Column("destination_port", sa.String(length=5), nullable=True),
        sa.Column("currency", sa.String(length=3), nullable=True),
        sa.Column("analysis", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column("ref", sa.String(length=64), nullable=False),
        sa.Column("status", sa.String(length=24), nullable=False),
        sa.Column("trade_direction", sa.String(length=8), nullable=False),
        sa.Column("incoterm", sa.String(length=3), nullable=True),
        sa.Column("incoterm_place", sa.String(length=200), nullable=True),
        sa.Column("payment_terms", sa.String(length=500), nullable=True),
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
            "destination_port IS NULL OR destination_port ~ '^[A-Z]{2}[A-Z0-9]{3}$'",
            name=op.f("ck_requirements_destination_port_format"),
        ),
        sa.CheckConstraint(
            "incoterm IS NULL OR incoterm IN ('EXW', 'FCA', 'FAS', 'FOB', 'CFR', 'CIF', 'CPT', 'CIP', 'DAP', 'DPU', 'DDP')",
            name=op.f("ck_requirements_incoterm_valid"),
        ),
        sa.CheckConstraint(
            "source_channel IN ('email', 'whatsapp', 'phone', 'portal', 'manual')",
            name=op.f("ck_requirements_source_channel_valid"),
        ),
        sa.CheckConstraint(
            "status IN ('new', 'analysing', 'quoted', 'won', 'lost', 'cancelled')",
            name=op.f("ck_requirements_status_valid"),
        ),
        sa.CheckConstraint(
            "trade_direction IN ('export', 'import')",
            name=op.f("ck_requirements_trade_direction_valid"),
        ),
        sa.CheckConstraint(
            "delivery_from IS NULL OR delivery_to IS NULL OR delivery_from <= delivery_to",
            name=op.f("ck_requirements_delivery_window_order"),
        ),
        sa.ForeignKeyConstraint(
            ["customer_id"],
            ["parties.id"],
            name=op.f("fk_requirements_customer_id_parties"),
            ondelete="RESTRICT",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_requirements")),
        sa.UniqueConstraint("tenant_id", "ref", name="uq_requirements_tenant_ref"),
    )
    op.create_index(
        "ix_requirements_board", "requirements", ["tenant_id", "status", "created_at"], unique=False
    )
    op.create_index(
        op.f("ix_requirements_customer_id"), "requirements", ["customer_id"], unique=False
    )
    op.create_index(
        op.f("ix_requirements_source_message_id"),
        "requirements",
        ["source_message_id"],
        unique=False,
    )
    op.create_index(op.f("ix_requirements_tenant_id"), "requirements", ["tenant_id"], unique=False)
    op.create_table(
        "quotations",
        sa.Column("revision", sa.Integer(), nullable=False),
        sa.Column("requirement_id", sa.Uuid(), nullable=True),
        sa.Column("customer_id", sa.Uuid(), nullable=False),
        sa.Column("supersedes_id", sa.Uuid(), nullable=True),
        sa.Column("valid_until", sa.Date(), nullable=True),
        sa.Column("sent_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("decided_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("decision_reason", sa.String(length=500), nullable=True),
        sa.Column("currency", sa.String(length=3), nullable=False),
        sa.Column("freight_amount", sa.Numeric(precision=18, scale=4), nullable=True),
        sa.Column("insurance_amount", sa.Numeric(precision=18, scale=4), nullable=True),
        sa.Column("insurance_rate_pct", sa.Numeric(precision=18, scale=4), nullable=True),
        sa.Column("insurance_cover_pct", sa.Numeric(precision=18, scale=4), nullable=False),
        sa.Column("discount_pct", sa.Numeric(precision=18, scale=4), nullable=True),
        sa.Column("discount_amount", sa.Numeric(precision=18, scale=4), nullable=True),
        sa.Column("pricing_status", sa.String(length=16), nullable=False),
        sa.Column("pricing_missing", postgresql.ARRAY(sa.String(length=32)), nullable=False),
        sa.Column("subtotal_amount", sa.Numeric(precision=18, scale=4), nullable=True),
        sa.Column("discount_total", sa.Numeric(precision=18, scale=4), nullable=True),
        sa.Column("goods_amount", sa.Numeric(precision=18, scale=4), nullable=True),
        sa.Column("insurance_total", sa.Numeric(precision=18, scale=4), nullable=True),
        sa.Column("total_amount", sa.Numeric(precision=18, scale=4), nullable=True),
        sa.Column("cost_total", sa.Numeric(precision=18, scale=4), nullable=True),
        sa.Column("margin_amount", sa.Numeric(precision=18, scale=4), nullable=True),
        sa.Column("margin_pct", sa.Numeric(precision=18, scale=4), nullable=True),
        sa.Column("ref", sa.String(length=64), nullable=False),
        sa.Column("status", sa.String(length=24), nullable=False),
        sa.Column("trade_direction", sa.String(length=8), nullable=False),
        sa.Column("incoterm", sa.String(length=3), nullable=True),
        sa.Column("incoterm_place", sa.String(length=200), nullable=True),
        sa.Column("payment_terms", sa.String(length=500), nullable=True),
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
            "(pricing_status = 'complete') = (total_amount IS NOT NULL)",
            name=op.f("ck_quotations_totals_when_priced"),
        ),
        sa.CheckConstraint("currency ~ '^[A-Z]{3}$'", name=op.f("ck_quotations_currency_format")),
        sa.CheckConstraint(
            "incoterm IS NULL OR incoterm IN ('EXW', 'FCA', 'FAS', 'FOB', 'CFR', 'CIF', 'CPT', 'CIP', 'DAP', 'DPU', 'DDP')",
            name=op.f("ck_quotations_incoterm_valid"),
        ),
        sa.CheckConstraint(
            "pricing_status IN ('complete', 'incomplete')",
            name=op.f("ck_quotations_pricing_status_valid"),
        ),
        sa.CheckConstraint(
            "status IN ('draft', 'sent', 'accepted', 'rejected', 'expired', 'superseded')",
            name=op.f("ck_quotations_status_valid"),
        ),
        sa.CheckConstraint(
            "trade_direction IN ('export', 'import')",
            name=op.f("ck_quotations_trade_direction_valid"),
        ),
        sa.CheckConstraint(
            "discount_amount IS NULL OR discount_amount >= 0",
            name=op.f("ck_quotations_discount_amount_non_negative"),
        ),
        sa.CheckConstraint(
            "discount_pct IS NULL OR (discount_pct >= 0 AND discount_pct <= 100)",
            name=op.f("ck_quotations_discount_pct_range"),
        ),
        sa.CheckConstraint(
            "discount_pct IS NULL OR discount_amount IS NULL",
            name=op.f("ck_quotations_one_discount_kind"),
        ),
        sa.CheckConstraint(
            "freight_amount IS NULL OR freight_amount >= 0",
            name=op.f("ck_quotations_freight_amount_non_negative"),
        ),
        sa.CheckConstraint(
            "insurance_amount IS NULL OR insurance_amount >= 0",
            name=op.f("ck_quotations_insurance_amount_non_negative"),
        ),
        sa.CheckConstraint(
            "insurance_amount IS NULL OR insurance_rate_pct IS NULL",
            name=op.f("ck_quotations_one_insurance_kind"),
        ),
        sa.CheckConstraint(
            "insurance_cover_pct >= 100 AND insurance_cover_pct <= 200",
            name=op.f("ck_quotations_cover_range"),
        ),
        sa.CheckConstraint(
            "insurance_rate_pct IS NULL OR (insurance_rate_pct >= 0 AND insurance_rate_pct <= 100)",
            name=op.f("ck_quotations_insurance_rate_pct_range"),
        ),
        sa.CheckConstraint("revision >= 1", name=op.f("ck_quotations_revision_positive")),
        sa.ForeignKeyConstraint(
            ["customer_id"],
            ["parties.id"],
            name=op.f("fk_quotations_customer_id_parties"),
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["requirement_id"],
            ["requirements.id"],
            name=op.f("fk_quotations_requirement_id_requirements"),
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["supersedes_id"],
            ["quotations.id"],
            name=op.f("fk_quotations_supersedes_id_quotations"),
            ondelete="RESTRICT",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_quotations")),
        sa.UniqueConstraint(
            "tenant_id", "ref", "revision", name="uq_quotations_tenant_ref_revision"
        ),
    )
    op.create_index(
        "ix_quotations_board", "quotations", ["tenant_id", "status", "created_at"], unique=False
    )
    op.create_index(op.f("ix_quotations_customer_id"), "quotations", ["customer_id"], unique=False)
    op.create_index(
        op.f("ix_quotations_requirement_id"), "quotations", ["requirement_id"], unique=False
    )
    op.create_index(op.f("ix_quotations_tenant_id"), "quotations", ["tenant_id"], unique=False)
    op.create_table(
        "requirement_lines",
        sa.Column("requirement_id", sa.Uuid(), nullable=False),
        sa.Column("description", sa.String(length=1000), nullable=False),
        sa.Column("grade", sa.String(length=200), nullable=True),
        sa.Column("specs", sa.Text(), nullable=True),
        sa.Column("quantity", sa.Numeric(precision=18, scale=4), nullable=True),
        sa.Column("unit", sa.String(length=8), nullable=True),
        sa.Column("target_price", sa.Numeric(precision=18, scale=4), nullable=True),
        sa.Column("analysis", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column("line_no", sa.Integer(), nullable=False),
        sa.Column("product_id", sa.Uuid(), nullable=True),
        sa.Column("packing", sa.String(length=200), nullable=True),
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
            "(quantity IS NULL) = (unit IS NULL)",
            name=op.f("ck_requirement_lines_quantity_has_unit"),
        ),
        sa.CheckConstraint("line_no >= 1", name=op.f("ck_requirement_lines_line_no_positive")),
        sa.CheckConstraint(
            "quantity IS NULL OR quantity > 0", name=op.f("ck_requirement_lines_quantity_positive")
        ),
        sa.CheckConstraint(
            "target_price IS NULL OR target_price >= 0",
            name=op.f("ck_requirement_lines_target_price_non_negative"),
        ),
        sa.ForeignKeyConstraint(
            ["product_id"],
            ["products.id"],
            name=op.f("fk_requirement_lines_product_id_products"),
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["requirement_id"],
            ["requirements.id"],
            name=op.f("fk_requirement_lines_requirement_id_requirements"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_requirement_lines")),
        sa.UniqueConstraint("requirement_id", "line_no", name="uq_requirement_lines_line_no"),
    )
    op.create_index(
        op.f("ix_requirement_lines_product_id"), "requirement_lines", ["product_id"], unique=False
    )
    op.create_index(
        op.f("ix_requirement_lines_requirement_id"),
        "requirement_lines",
        ["requirement_id"],
        unique=False,
    )
    op.create_index(
        op.f("ix_requirement_lines_tenant_id"), "requirement_lines", ["tenant_id"], unique=False
    )
    op.create_table(
        "quotation_lines",
        sa.Column("quotation_id", sa.Uuid(), nullable=False),
        sa.Column("requirement_line_id", sa.Uuid(), nullable=True),
        sa.Column("price_source", sa.String(length=24), nullable=False),
        sa.Column("price_source_ref", sa.String(length=120), nullable=True),
        sa.Column("unit_price", sa.Numeric(precision=18, scale=4), nullable=True),
        sa.Column("discount_pct", sa.Numeric(precision=18, scale=4), nullable=False),
        sa.Column("line_amount", sa.Numeric(precision=18, scale=4), nullable=True),
        sa.Column("line_discount", sa.Numeric(precision=18, scale=4), nullable=True),
        sa.Column("line_total", sa.Numeric(precision=18, scale=4), nullable=True),
        sa.Column("unit_cost", sa.Numeric(precision=18, scale=4), nullable=True),
        sa.Column("cost_source", sa.String(length=24), nullable=True),
        sa.Column("cost_source_ref", sa.String(length=120), nullable=True),
        sa.Column("supplier_id", sa.Uuid(), nullable=True),
        sa.Column("line_no", sa.Integer(), nullable=False),
        sa.Column("product_id", sa.Uuid(), nullable=True),
        sa.Column("description", sa.String(length=1000), nullable=False),
        sa.Column("quantity", sa.Numeric(precision=18, scale=4), nullable=False),
        sa.Column("unit", sa.String(length=8), nullable=False),
        sa.Column("packing", sa.String(length=200), nullable=True),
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
            "cost_source IS NULL OR cost_source IN ('manual', 'purchase_order')",
            name=op.f("ck_quotation_lines_cost_source_valid"),
        ),
        sa.CheckConstraint(
            "price_source IN ('manual', 'last_quotation', 'last_sales_order', 'none')",
            name=op.f("ck_quotation_lines_price_source_valid"),
        ),
        sa.CheckConstraint(
            "discount_pct >= 0 AND discount_pct <= 100",
            name=op.f("ck_quotation_lines_discount_pct_range"),
        ),
        sa.CheckConstraint("line_no >= 1", name=op.f("ck_quotation_lines_line_no_positive")),
        sa.CheckConstraint("quantity > 0", name=op.f("ck_quotation_lines_quantity_positive")),
        sa.CheckConstraint(
            "unit_cost IS NULL OR unit_cost >= 0",
            name=op.f("ck_quotation_lines_unit_cost_non_negative"),
        ),
        sa.CheckConstraint(
            "unit_price IS NULL OR unit_price >= 0",
            name=op.f("ck_quotation_lines_unit_price_non_negative"),
        ),
        sa.ForeignKeyConstraint(
            ["product_id"],
            ["products.id"],
            name=op.f("fk_quotation_lines_product_id_products"),
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["quotation_id"],
            ["quotations.id"],
            name=op.f("fk_quotation_lines_quotation_id_quotations"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["requirement_line_id"],
            ["requirement_lines.id"],
            name=op.f("fk_quotation_lines_requirement_line_id_requirement_lines"),
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["supplier_id"],
            ["parties.id"],
            name=op.f("fk_quotation_lines_supplier_id_parties"),
            ondelete="RESTRICT",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_quotation_lines")),
        sa.UniqueConstraint("quotation_id", "line_no", name="uq_quotation_lines_line_no"),
    )
    op.create_index(
        op.f("ix_quotation_lines_product_id"), "quotation_lines", ["product_id"], unique=False
    )
    op.create_index(
        op.f("ix_quotation_lines_quotation_id"), "quotation_lines", ["quotation_id"], unique=False
    )
    op.create_index(
        op.f("ix_quotation_lines_tenant_id"), "quotation_lines", ["tenant_id"], unique=False
    )
    op.create_table(
        "sales_orders",
        sa.Column("quotation_id", sa.Uuid(), nullable=True),
        sa.Column("requirement_id", sa.Uuid(), nullable=True),
        sa.Column("customer_id", sa.Uuid(), nullable=False),
        sa.Column("customer_po_number", sa.String(length=100), nullable=True),
        sa.Column("customer_po_date", sa.Date(), nullable=True),
        sa.Column("pi_number", sa.String(length=64), nullable=True),
        sa.Column("pi_date", sa.Date(), nullable=True),
        sa.Column("payment_method", sa.String(length=16), nullable=True),
        sa.Column("advance_pct", sa.Numeric(precision=18, scale=4), nullable=True),
        sa.Column("advance_amount", sa.Numeric(precision=18, scale=4), nullable=True),
        sa.Column("latest_ship_date", sa.Date(), nullable=True),
        sa.Column("partial_shipment_allowed", sa.Boolean(), nullable=True),
        sa.Column("transhipment_allowed", sa.Boolean(), nullable=True),
        sa.Column("confirmed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("status_reason", sa.String(length=500), nullable=True),
        sa.Column("currency", sa.String(length=3), nullable=False),
        sa.Column("freight_amount", sa.Numeric(precision=18, scale=4), nullable=True),
        sa.Column("insurance_amount", sa.Numeric(precision=18, scale=4), nullable=True),
        sa.Column("insurance_rate_pct", sa.Numeric(precision=18, scale=4), nullable=True),
        sa.Column("insurance_cover_pct", sa.Numeric(precision=18, scale=4), nullable=False),
        sa.Column("discount_pct", sa.Numeric(precision=18, scale=4), nullable=True),
        sa.Column("discount_amount", sa.Numeric(precision=18, scale=4), nullable=True),
        sa.Column("pricing_status", sa.String(length=16), nullable=False),
        sa.Column("pricing_missing", postgresql.ARRAY(sa.String(length=32)), nullable=False),
        sa.Column("subtotal_amount", sa.Numeric(precision=18, scale=4), nullable=True),
        sa.Column("discount_total", sa.Numeric(precision=18, scale=4), nullable=True),
        sa.Column("goods_amount", sa.Numeric(precision=18, scale=4), nullable=True),
        sa.Column("insurance_total", sa.Numeric(precision=18, scale=4), nullable=True),
        sa.Column("total_amount", sa.Numeric(precision=18, scale=4), nullable=True),
        sa.Column("cost_total", sa.Numeric(precision=18, scale=4), nullable=True),
        sa.Column("margin_amount", sa.Numeric(precision=18, scale=4), nullable=True),
        sa.Column("margin_pct", sa.Numeric(precision=18, scale=4), nullable=True),
        sa.Column("ref", sa.String(length=64), nullable=False),
        sa.Column("status", sa.String(length=24), nullable=False),
        sa.Column("trade_direction", sa.String(length=8), nullable=False),
        sa.Column("incoterm", sa.String(length=3), nullable=True),
        sa.Column("incoterm_place", sa.String(length=200), nullable=True),
        sa.Column("payment_terms", sa.String(length=500), nullable=True),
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
            "(pricing_status = 'complete') = (total_amount IS NOT NULL)",
            name=op.f("ck_sales_orders_totals_when_priced"),
        ),
        sa.CheckConstraint("currency ~ '^[A-Z]{3}$'", name=op.f("ck_sales_orders_currency_format")),
        sa.CheckConstraint(
            "incoterm IS NULL OR incoterm IN ('EXW', 'FCA', 'FAS', 'FOB', 'CFR', 'CIF', 'CPT', 'CIP', 'DAP', 'DPU', 'DDP')",
            name=op.f("ck_sales_orders_incoterm_valid"),
        ),
        sa.CheckConstraint(
            "payment_method IS NULL OR payment_method IN ('advance', 'lc_sight', 'lc_usance', 'cad', 'dp', 'da', 'open_account', 'mixed')",
            name=op.f("ck_sales_orders_payment_method_valid"),
        ),
        sa.CheckConstraint(
            "pricing_status IN ('complete', 'incomplete')",
            name=op.f("ck_sales_orders_pricing_status_valid"),
        ),
        sa.CheckConstraint(
            "status IN ('draft', 'pi_issued', 'confirmed', 'partially_shipped', 'shipped', 'closed', 'cancelled')",
            name=op.f("ck_sales_orders_status_valid"),
        ),
        sa.CheckConstraint(
            "trade_direction IN ('export', 'import')",
            name=op.f("ck_sales_orders_trade_direction_valid"),
        ),
        sa.CheckConstraint(
            "advance_amount IS NULL OR advance_amount >= 0",
            name=op.f("ck_sales_orders_advance_amount_non_negative"),
        ),
        sa.CheckConstraint(
            "advance_pct IS NULL OR (advance_pct >= 0 AND advance_pct <= 100)",
            name=op.f("ck_sales_orders_advance_pct_range"),
        ),
        sa.CheckConstraint(
            "discount_amount IS NULL OR discount_amount >= 0",
            name=op.f("ck_sales_orders_discount_amount_non_negative"),
        ),
        sa.CheckConstraint(
            "discount_pct IS NULL OR (discount_pct >= 0 AND discount_pct <= 100)",
            name=op.f("ck_sales_orders_discount_pct_range"),
        ),
        sa.CheckConstraint(
            "discount_pct IS NULL OR discount_amount IS NULL",
            name=op.f("ck_sales_orders_one_discount_kind"),
        ),
        sa.CheckConstraint(
            "freight_amount IS NULL OR freight_amount >= 0",
            name=op.f("ck_sales_orders_freight_amount_non_negative"),
        ),
        sa.CheckConstraint(
            "insurance_amount IS NULL OR insurance_amount >= 0",
            name=op.f("ck_sales_orders_insurance_amount_non_negative"),
        ),
        sa.CheckConstraint(
            "insurance_amount IS NULL OR insurance_rate_pct IS NULL",
            name=op.f("ck_sales_orders_one_insurance_kind"),
        ),
        sa.CheckConstraint(
            "insurance_cover_pct >= 100 AND insurance_cover_pct <= 200",
            name=op.f("ck_sales_orders_cover_range"),
        ),
        sa.CheckConstraint(
            "insurance_rate_pct IS NULL OR (insurance_rate_pct >= 0 AND insurance_rate_pct <= 100)",
            name=op.f("ck_sales_orders_insurance_rate_pct_range"),
        ),
        sa.ForeignKeyConstraint(
            ["customer_id"],
            ["parties.id"],
            name=op.f("fk_sales_orders_customer_id_parties"),
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["quotation_id"],
            ["quotations.id"],
            name=op.f("fk_sales_orders_quotation_id_quotations"),
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["requirement_id"],
            ["requirements.id"],
            name=op.f("fk_sales_orders_requirement_id_requirements"),
            ondelete="RESTRICT",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_sales_orders")),
        sa.UniqueConstraint("tenant_id", "ref", name="uq_sales_orders_tenant_ref"),
    )
    op.create_index(
        "ix_sales_orders_board", "sales_orders", ["tenant_id", "status", "created_at"], unique=False
    )
    op.create_index(
        op.f("ix_sales_orders_customer_id"), "sales_orders", ["customer_id"], unique=False
    )
    op.create_index(
        op.f("ix_sales_orders_quotation_id"), "sales_orders", ["quotation_id"], unique=False
    )
    op.create_index(op.f("ix_sales_orders_tenant_id"), "sales_orders", ["tenant_id"], unique=False)
    op.create_index(
        "uq_sales_orders_tenant_pi_number",
        "sales_orders",
        ["tenant_id", "pi_number"],
        unique=True,
        postgresql_where=sa.text("pi_number IS NOT NULL"),
    )
    op.create_table(
        "purchase_orders",
        sa.Column("supplier_id", sa.Uuid(), nullable=False),
        sa.Column("sales_order_id", sa.Uuid(), nullable=True),
        sa.Column("order_date", sa.Date(), nullable=False),
        sa.Column("cargo_ready_date", sa.Date(), nullable=True),
        sa.Column("status_reason", sa.String(length=500), nullable=True),
        sa.Column("currency", sa.String(length=3), nullable=False),
        sa.Column("freight_amount", sa.Numeric(precision=18, scale=4), nullable=True),
        sa.Column("insurance_amount", sa.Numeric(precision=18, scale=4), nullable=True),
        sa.Column("insurance_rate_pct", sa.Numeric(precision=18, scale=4), nullable=True),
        sa.Column("insurance_cover_pct", sa.Numeric(precision=18, scale=4), nullable=False),
        sa.Column("discount_pct", sa.Numeric(precision=18, scale=4), nullable=True),
        sa.Column("discount_amount", sa.Numeric(precision=18, scale=4), nullable=True),
        sa.Column("pricing_status", sa.String(length=16), nullable=False),
        sa.Column("pricing_missing", postgresql.ARRAY(sa.String(length=32)), nullable=False),
        sa.Column("subtotal_amount", sa.Numeric(precision=18, scale=4), nullable=True),
        sa.Column("discount_total", sa.Numeric(precision=18, scale=4), nullable=True),
        sa.Column("goods_amount", sa.Numeric(precision=18, scale=4), nullable=True),
        sa.Column("insurance_total", sa.Numeric(precision=18, scale=4), nullable=True),
        sa.Column("total_amount", sa.Numeric(precision=18, scale=4), nullable=True),
        sa.Column("cost_total", sa.Numeric(precision=18, scale=4), nullable=True),
        sa.Column("margin_amount", sa.Numeric(precision=18, scale=4), nullable=True),
        sa.Column("margin_pct", sa.Numeric(precision=18, scale=4), nullable=True),
        sa.Column("ref", sa.String(length=64), nullable=False),
        sa.Column("status", sa.String(length=24), nullable=False),
        sa.Column("trade_direction", sa.String(length=8), nullable=False),
        sa.Column("incoterm", sa.String(length=3), nullable=True),
        sa.Column("incoterm_place", sa.String(length=200), nullable=True),
        sa.Column("payment_terms", sa.String(length=500), nullable=True),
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
            "(pricing_status = 'complete') = (total_amount IS NOT NULL)",
            name=op.f("ck_purchase_orders_totals_when_priced"),
        ),
        sa.CheckConstraint(
            "currency ~ '^[A-Z]{3}$'", name=op.f("ck_purchase_orders_currency_format")
        ),
        sa.CheckConstraint(
            "incoterm IS NULL OR incoterm IN ('EXW', 'FCA', 'FAS', 'FOB', 'CFR', 'CIF', 'CPT', 'CIP', 'DAP', 'DPU', 'DDP')",
            name=op.f("ck_purchase_orders_incoterm_valid"),
        ),
        sa.CheckConstraint(
            "pricing_status IN ('complete', 'incomplete')",
            name=op.f("ck_purchase_orders_pricing_status_valid"),
        ),
        sa.CheckConstraint(
            "status IN ('draft', 'issued', 'acknowledged', 'in_production', 'ready', 'dispatched', 'closed', 'cancelled')",
            name=op.f("ck_purchase_orders_status_valid"),
        ),
        sa.CheckConstraint(
            "trade_direction IN ('export', 'import')",
            name=op.f("ck_purchase_orders_trade_direction_valid"),
        ),
        sa.CheckConstraint(
            "discount_amount IS NULL OR discount_amount >= 0",
            name=op.f("ck_purchase_orders_discount_amount_non_negative"),
        ),
        sa.CheckConstraint(
            "discount_pct IS NULL OR (discount_pct >= 0 AND discount_pct <= 100)",
            name=op.f("ck_purchase_orders_discount_pct_range"),
        ),
        sa.CheckConstraint(
            "discount_pct IS NULL OR discount_amount IS NULL",
            name=op.f("ck_purchase_orders_one_discount_kind"),
        ),
        sa.CheckConstraint(
            "freight_amount IS NULL OR freight_amount >= 0",
            name=op.f("ck_purchase_orders_freight_amount_non_negative"),
        ),
        sa.CheckConstraint(
            "insurance_amount IS NULL OR insurance_amount >= 0",
            name=op.f("ck_purchase_orders_insurance_amount_non_negative"),
        ),
        sa.CheckConstraint(
            "insurance_amount IS NULL OR insurance_rate_pct IS NULL",
            name=op.f("ck_purchase_orders_one_insurance_kind"),
        ),
        sa.CheckConstraint(
            "insurance_cover_pct >= 100 AND insurance_cover_pct <= 200",
            name=op.f("ck_purchase_orders_cover_range"),
        ),
        sa.CheckConstraint(
            "insurance_rate_pct IS NULL OR (insurance_rate_pct >= 0 AND insurance_rate_pct <= 100)",
            name=op.f("ck_purchase_orders_insurance_rate_pct_range"),
        ),
        sa.ForeignKeyConstraint(
            ["sales_order_id"],
            ["sales_orders.id"],
            name=op.f("fk_purchase_orders_sales_order_id_sales_orders"),
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["supplier_id"],
            ["parties.id"],
            name=op.f("fk_purchase_orders_supplier_id_parties"),
            ondelete="RESTRICT",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_purchase_orders")),
        sa.UniqueConstraint("tenant_id", "ref", name="uq_purchase_orders_tenant_ref"),
    )
    op.create_index(
        "ix_purchase_orders_board",
        "purchase_orders",
        ["tenant_id", "status", "created_at"],
        unique=False,
    )
    op.create_index(
        op.f("ix_purchase_orders_sales_order_id"),
        "purchase_orders",
        ["sales_order_id"],
        unique=False,
    )
    op.create_index(
        op.f("ix_purchase_orders_supplier_id"), "purchase_orders", ["supplier_id"], unique=False
    )
    op.create_index(
        op.f("ix_purchase_orders_tenant_id"), "purchase_orders", ["tenant_id"], unique=False
    )
    op.create_table(
        "sales_order_lines",
        sa.Column("sales_order_id", sa.Uuid(), nullable=False),
        sa.Column("quotation_line_id", sa.Uuid(), nullable=True),
        sa.Column("product_id", sa.Uuid(), nullable=False),
        sa.Column("unit_price", sa.Numeric(precision=18, scale=4), nullable=True),
        sa.Column("discount_pct", sa.Numeric(precision=18, scale=4), nullable=False),
        sa.Column("line_amount", sa.Numeric(precision=18, scale=4), nullable=True),
        sa.Column("line_discount", sa.Numeric(precision=18, scale=4), nullable=True),
        sa.Column("line_total", sa.Numeric(precision=18, scale=4), nullable=True),
        sa.Column("unit_cost", sa.Numeric(precision=18, scale=4), nullable=True),
        sa.Column("cost_source", sa.String(length=24), nullable=True),
        sa.Column("cost_source_ref", sa.String(length=120), nullable=True),
        sa.Column("supplier_id", sa.Uuid(), nullable=True),
        sa.Column("line_no", sa.Integer(), nullable=False),
        sa.Column("description", sa.String(length=1000), nullable=False),
        sa.Column("quantity", sa.Numeric(precision=18, scale=4), nullable=False),
        sa.Column("unit", sa.String(length=8), nullable=False),
        sa.Column("packing", sa.String(length=200), nullable=True),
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
            "cost_source IS NULL OR cost_source IN ('manual', 'purchase_order')",
            name=op.f("ck_sales_order_lines_cost_source_valid"),
        ),
        sa.CheckConstraint(
            "discount_pct >= 0 AND discount_pct <= 100",
            name=op.f("ck_sales_order_lines_discount_pct_range"),
        ),
        sa.CheckConstraint("line_no >= 1", name=op.f("ck_sales_order_lines_line_no_positive")),
        sa.CheckConstraint("quantity > 0", name=op.f("ck_sales_order_lines_quantity_positive")),
        sa.CheckConstraint(
            "unit_cost IS NULL OR unit_cost >= 0",
            name=op.f("ck_sales_order_lines_unit_cost_non_negative"),
        ),
        sa.CheckConstraint(
            "unit_price IS NULL OR unit_price >= 0",
            name=op.f("ck_sales_order_lines_unit_price_non_negative"),
        ),
        sa.ForeignKeyConstraint(
            ["product_id"],
            ["products.id"],
            name=op.f("fk_sales_order_lines_product_id_products"),
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["quotation_line_id"],
            ["quotation_lines.id"],
            name=op.f("fk_sales_order_lines_quotation_line_id_quotation_lines"),
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["sales_order_id"],
            ["sales_orders.id"],
            name=op.f("fk_sales_order_lines_sales_order_id_sales_orders"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["supplier_id"],
            ["parties.id"],
            name=op.f("fk_sales_order_lines_supplier_id_parties"),
            ondelete="RESTRICT",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_sales_order_lines")),
        sa.UniqueConstraint("sales_order_id", "line_no", name="uq_sales_order_lines_line_no"),
    )
    op.create_index(
        op.f("ix_sales_order_lines_product_id"), "sales_order_lines", ["product_id"], unique=False
    )
    op.create_index(
        op.f("ix_sales_order_lines_sales_order_id"),
        "sales_order_lines",
        ["sales_order_id"],
        unique=False,
    )
    op.create_index(
        op.f("ix_sales_order_lines_tenant_id"), "sales_order_lines", ["tenant_id"], unique=False
    )
    op.create_table(
        "purchase_order_lines",
        sa.Column("purchase_order_id", sa.Uuid(), nullable=False),
        sa.Column("sales_order_line_id", sa.Uuid(), nullable=True),
        sa.Column("product_id", sa.Uuid(), nullable=False),
        sa.Column("unit_price", sa.Numeric(precision=18, scale=4), nullable=True),
        sa.Column("discount_pct", sa.Numeric(precision=18, scale=4), nullable=False),
        sa.Column("line_amount", sa.Numeric(precision=18, scale=4), nullable=True),
        sa.Column("line_discount", sa.Numeric(precision=18, scale=4), nullable=True),
        sa.Column("line_total", sa.Numeric(precision=18, scale=4), nullable=True),
        sa.Column("line_no", sa.Integer(), nullable=False),
        sa.Column("description", sa.String(length=1000), nullable=False),
        sa.Column("quantity", sa.Numeric(precision=18, scale=4), nullable=False),
        sa.Column("unit", sa.String(length=8), nullable=False),
        sa.Column("packing", sa.String(length=200), nullable=True),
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
            "discount_pct >= 0 AND discount_pct <= 100",
            name=op.f("ck_purchase_order_lines_discount_pct_range"),
        ),
        sa.CheckConstraint("line_no >= 1", name=op.f("ck_purchase_order_lines_line_no_positive")),
        sa.CheckConstraint("quantity > 0", name=op.f("ck_purchase_order_lines_quantity_positive")),
        sa.CheckConstraint(
            "unit_price IS NULL OR unit_price >= 0",
            name=op.f("ck_purchase_order_lines_unit_price_non_negative"),
        ),
        sa.ForeignKeyConstraint(
            ["product_id"],
            ["products.id"],
            name=op.f("fk_purchase_order_lines_product_id_products"),
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["purchase_order_id"],
            ["purchase_orders.id"],
            name=op.f("fk_purchase_order_lines_purchase_order_id_purchase_orders"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["sales_order_line_id"],
            ["sales_order_lines.id"],
            name=op.f("fk_purchase_order_lines_sales_order_line_id_sales_order_lines"),
            ondelete="SET NULL",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_purchase_order_lines")),
        sa.UniqueConstraint("purchase_order_id", "line_no", name="uq_purchase_order_lines_line_no"),
    )
    op.create_index(
        op.f("ix_purchase_order_lines_product_id"),
        "purchase_order_lines",
        ["product_id"],
        unique=False,
    )
    op.create_index(
        op.f("ix_purchase_order_lines_purchase_order_id"),
        "purchase_order_lines",
        ["purchase_order_id"],
        unique=False,
    )
    op.create_index(
        op.f("ix_purchase_order_lines_sales_order_line_id"),
        "purchase_order_lines",
        ["sales_order_line_id"],
        unique=False,
    )
    op.create_index(
        op.f("ix_purchase_order_lines_tenant_id"),
        "purchase_order_lines",
        ["tenant_id"],
        unique=False,
    )

    for table in TENANT_TABLES:
        for statement in tenant_rls_sql(table):
            op.execute(statement)


def downgrade() -> None:
    for table in reversed(TENANT_TABLES):
        op.drop_table(table)

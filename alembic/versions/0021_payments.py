"""payments: invoices, payments received, allocations, FX rates, settings, reminders,
realisation records, incentive claims

Revision ID: 0021
Revises: 0020
Create Date: 2026-12-01

ADR 0043-0045. Every table is tenant-scoped with forced RLS. Ageing is computed from
`invoices.outstanding_amount` (no separate receivables table). Realisation stage codes and
incentive programme codes are country-pack data, so they carry a format check only.
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

from app.db.rls import tenant_rls_sql

revision: str = "0021"
down_revision: str | None = "0020"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

# Creation order (foreign keys); dropped in reverse.
TENANT_TABLES = (
    "fx_rates",
    "payment_settings",
    "payments_received",
    "invoices",
    "incentive_claims",
    "payment_allocations",
    "payment_reminders",
    "realisation_records",
)


def upgrade() -> None:
    op.create_table(
        "fx_rates",
        sa.Column("base", sa.String(length=3), nullable=False),
        sa.Column("quote", sa.String(length=3), nullable=False),
        sa.Column("rate_date", sa.Date(), nullable=False),
        sa.Column("rate", sa.Numeric(precision=18, scale=8), nullable=False),
        sa.Column("source", sa.String(length=16), nullable=False),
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
        sa.CheckConstraint("base ~ '^[A-Z]{3}$'", name=op.f("ck_fx_rates_base_format")),
        sa.CheckConstraint("quote ~ '^[A-Z]{3}$'", name=op.f("ck_fx_rates_quote_format")),
        sa.CheckConstraint(
            "source IN ('manual', 'bank', 'reference')", name=op.f("ck_fx_rates_source_valid")
        ),
        sa.CheckConstraint("base <> quote", name=op.f("ck_fx_rates_distinct_currencies")),
        sa.CheckConstraint("rate > 0", name=op.f("ck_fx_rates_rate_positive")),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_fx_rates")),
    )
    op.create_index(op.f("ix_fx_rates_tenant_id"), "fx_rates", ["tenant_id"], unique=False)
    op.create_index(
        "uq_fx_rates_tenant_pair_date_source",
        "fx_rates",
        ["tenant_id", "base", "quote", "rate_date", "source"],
        unique=True,
    )
    op.create_table(
        "payment_settings",
        sa.Column("auto_apply_max_amount", sa.Numeric(precision=18, scale=4), nullable=True),
        sa.Column("auto_apply_currency", sa.String(length=3), nullable=True),
        sa.Column("auto_apply_min_confidence", sa.Numeric(precision=5, scale=4), nullable=False),
        sa.Column("charges_tolerance_pct", sa.Numeric(precision=18, scale=4), nullable=False),
        sa.Column("charges_caps", postgresql.JSONB(astext_type=sa.Text()), nullable=True),
        sa.Column("reminders_enabled", sa.Boolean(), nullable=False),
        sa.Column("reminder_min_gap_days", sa.Integer(), nullable=False),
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
            "auto_apply_currency IS NULL OR auto_apply_currency ~ '^[A-Z]{3}$'",
            name=op.f("ck_payment_settings_auto_apply_currency_format"),
        ),
        sa.CheckConstraint(
            "(auto_apply_max_amount IS NULL) = (auto_apply_currency IS NULL)",
            name=op.f("ck_payment_settings_auto_apply_has_currency"),
        ),
        sa.CheckConstraint(
            "auto_apply_max_amount IS NULL OR auto_apply_max_amount >= 0",
            name=op.f("ck_payment_settings_auto_apply_max_amount_non_negative"),
        ),
        sa.CheckConstraint(
            "auto_apply_min_confidence >= 0.5 AND auto_apply_min_confidence <= 1",
            name=op.f("ck_payment_settings_auto_apply_confidence_range"),
        ),
        sa.CheckConstraint(
            "charges_tolerance_pct >= 0 AND charges_tolerance_pct <= 20",
            name=op.f("ck_payment_settings_charges_pct_range"),
        ),
        sa.CheckConstraint(
            "reminder_min_gap_days >= 1 AND reminder_min_gap_days <= 60",
            name=op.f("ck_payment_settings_gap_range"),
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_payment_settings")),
    )
    op.create_index(
        op.f("ix_payment_settings_tenant_id"), "payment_settings", ["tenant_id"], unique=False
    )
    op.create_index("uq_payment_settings_tenant", "payment_settings", ["tenant_id"], unique=True)
    op.create_table(
        "payments_received",
        sa.Column("amount", sa.Numeric(precision=18, scale=4), nullable=False),
        sa.Column("currency", sa.String(length=3), nullable=False),
        sa.Column("value_date", sa.Date(), nullable=False),
        sa.Column("payer_party_id", sa.Uuid(), nullable=True),
        sa.Column("payer_name", sa.String(length=300), nullable=True),
        sa.Column("remitter_text", sa.Text(), nullable=True),
        sa.Column("bank_reference", sa.String(length=120), nullable=True),
        sa.Column("bank_charges", sa.Numeric(precision=18, scale=4), nullable=True),
        sa.Column("converted_amount", sa.Numeric(precision=18, scale=4), nullable=True),
        sa.Column("converted_currency", sa.String(length=3), nullable=True),
        sa.Column("fx_rate", sa.Numeric(precision=18, scale=8), nullable=True),
        sa.Column("fx_rate_date", sa.Date(), nullable=True),
        sa.Column("source", sa.String(length=16), nullable=False),
        sa.Column("source_document_id", sa.Uuid(), nullable=True),
        sa.Column("allocated_amount", sa.Numeric(precision=18, scale=4), nullable=False),
        sa.Column("status", sa.String(length=24), nullable=False),
        sa.Column("dedupe_key", sa.String(length=200), nullable=True),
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
            "converted_currency IS NULL OR converted_currency ~ '^[A-Z]{3}$'",
            name=op.f("ck_payments_received_converted_currency_format"),
        ),
        sa.CheckConstraint(
            "currency ~ '^[A-Z]{3}$'", name=op.f("ck_payments_received_currency_format")
        ),
        sa.CheckConstraint(
            "source IN ('manual', 'advice_email', 'upload', 'statement_line')",
            name=op.f("ck_payments_received_source_valid"),
        ),
        sa.CheckConstraint(
            "status IN ('unallocated', 'partially_allocated', 'allocated')",
            name=op.f("ck_payments_received_status_valid"),
        ),
        sa.CheckConstraint(
            "(converted_amount IS NULL) = (converted_currency IS NULL) AND (converted_amount IS NULL) = (fx_rate IS NULL) AND (converted_amount IS NULL) = (fx_rate_date IS NULL)",
            name=op.f("ck_payments_received_conversion_complete"),
        ),
        sa.CheckConstraint(
            "allocated_amount >= 0 AND allocated_amount <= amount",
            name=op.f("ck_payments_received_allocated_range"),
        ),
        sa.CheckConstraint("amount > 0", name=op.f("ck_payments_received_amount_positive")),
        sa.CheckConstraint(
            "bank_charges IS NULL OR bank_charges >= 0",
            name=op.f("ck_payments_received_bank_charges_non_negative"),
        ),
        sa.CheckConstraint(
            "fx_rate IS NULL OR fx_rate > 0", name=op.f("ck_payments_received_fx_rate_positive")
        ),
        sa.ForeignKeyConstraint(
            ["payer_party_id"],
            ["parties.id"],
            name=op.f("fk_payments_received_payer_party_id_parties"),
            ondelete="RESTRICT",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_payments_received")),
    )
    op.create_index(
        "ix_payments_received_bank_reference",
        "payments_received",
        ["tenant_id", "bank_reference"],
        unique=False,
    )
    op.create_index(
        "ix_payments_received_status",
        "payments_received",
        ["tenant_id", "status", "value_date"],
        unique=False,
    )
    op.create_index(
        op.f("ix_payments_received_tenant_id"), "payments_received", ["tenant_id"], unique=False
    )
    op.create_index(
        "uq_payments_received_dedupe",
        "payments_received",
        ["tenant_id", "dedupe_key"],
        unique=True,
        postgresql_where=sa.text("dedupe_key IS NOT NULL"),
    )
    op.create_table(
        "invoices",
        sa.Column("ref", sa.String(length=64), nullable=False),
        sa.Column("kind", sa.String(length=16), nullable=False),
        sa.Column("status", sa.String(length=16), nullable=False),
        sa.Column("trade_direction", sa.String(length=8), nullable=False),
        sa.Column("sales_order_id", sa.Uuid(), nullable=True),
        sa.Column("shipment_id", sa.Uuid(), nullable=True),
        sa.Column("customer_id", sa.Uuid(), nullable=False),
        sa.Column("pi_number", sa.String(length=64), nullable=True),
        sa.Column("buyer_reference", sa.String(length=100), nullable=True),
        sa.Column("currency", sa.String(length=3), nullable=False),
        sa.Column("issue_date", sa.Date(), nullable=False),
        sa.Column("due_date", sa.Date(), nullable=False),
        sa.Column("payment_terms_days", sa.Integer(), nullable=True),
        sa.Column("total_amount", sa.Numeric(precision=18, scale=4), nullable=False),
        sa.Column("settled_amount", sa.Numeric(precision=18, scale=4), nullable=False),
        sa.Column("outstanding_amount", sa.Numeric(precision=18, scale=4), nullable=False),
        sa.Column("settled_on", sa.Date(), nullable=True),
        sa.Column("cancel_reason", sa.String(length=500), nullable=True),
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
            "(status = 'paid') = (outstanding_amount = 0 AND status <> 'cancelled')",
            name=op.f("ck_invoices_paid_when_settled"),
        ),
        sa.CheckConstraint("currency ~ '^[A-Z]{3}$'", name=op.f("ck_invoices_currency_format")),
        sa.CheckConstraint(
            "kind IN ('commercial', 'proforma')", name=op.f("ck_invoices_kind_valid")
        ),
        sa.CheckConstraint(
            "status <> 'cancelled' OR cancel_reason IS NOT NULL",
            name=op.f("ck_invoices_cancel_reason"),
        ),
        sa.CheckConstraint(
            "status IN ('open', 'partially_paid', 'paid', 'cancelled')",
            name=op.f("ck_invoices_status_valid"),
        ),
        sa.CheckConstraint(
            "trade_direction IN ('export', 'import')",
            name=op.f("ck_invoices_trade_direction_valid"),
        ),
        sa.CheckConstraint("due_date >= issue_date", name=op.f("ck_invoices_due_after_issue")),
        sa.CheckConstraint(
            "outstanding_amount = total_amount - settled_amount",
            name=op.f("ck_invoices_outstanding_is_balance"),
        ),
        sa.CheckConstraint(
            "payment_terms_days IS NULL OR payment_terms_days >= 0",
            name=op.f("ck_invoices_terms_non_negative"),
        ),
        sa.CheckConstraint(
            "settled_amount >= 0 AND settled_amount <= total_amount",
            name=op.f("ck_invoices_settled_range"),
        ),
        sa.CheckConstraint("total_amount > 0", name=op.f("ck_invoices_total_amount_positive")),
        sa.ForeignKeyConstraint(
            ["customer_id"],
            ["parties.id"],
            name=op.f("fk_invoices_customer_id_parties"),
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["sales_order_id"],
            ["sales_orders.id"],
            name=op.f("fk_invoices_sales_order_id_sales_orders"),
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["shipment_id"],
            ["shipments.id"],
            name=op.f("fk_invoices_shipment_id_shipments"),
            ondelete="RESTRICT",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_invoices")),
    )
    op.create_index(
        "ix_invoices_ageing", "invoices", ["tenant_id", "status", "due_date"], unique=False
    )
    op.create_index(
        "ix_invoices_customer", "invoices", ["tenant_id", "customer_id", "status"], unique=False
    )
    op.create_index(
        op.f("ix_invoices_sales_order_id"), "invoices", ["sales_order_id"], unique=False
    )
    op.create_index(op.f("ix_invoices_shipment_id"), "invoices", ["shipment_id"], unique=False)
    op.create_index(op.f("ix_invoices_tenant_id"), "invoices", ["tenant_id"], unique=False)
    op.create_index("uq_invoices_tenant_ref", "invoices", ["tenant_id", "ref"], unique=True)
    op.create_table(
        "incentive_claims",
        sa.Column("pack_code", sa.String(length=8), nullable=False),
        sa.Column("programme_code", sa.String(length=48), nullable=False),
        sa.Column("shipment_id", sa.Uuid(), nullable=False),
        sa.Column("invoice_id", sa.Uuid(), nullable=True),
        sa.Column("declaration_ref", sa.String(length=64), nullable=True),
        sa.Column("declaration_date", sa.Date(), nullable=True),
        sa.Column("declaration_data", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column("currency", sa.String(length=3), nullable=True),
        sa.Column("expected_amount", sa.Numeric(precision=18, scale=4), nullable=True),
        sa.Column("claimed_amount", sa.Numeric(precision=18, scale=4), nullable=True),
        sa.Column("received_amount", sa.Numeric(precision=18, scale=4), nullable=True),
        sa.Column("status", sa.String(length=16), nullable=False),
        sa.Column("blockers", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column("claim_deadline", sa.Date(), nullable=True),
        sa.Column("scrip_ref", sa.String(length=100), nullable=True),
        sa.Column("broker_party_id", sa.Uuid(), nullable=True),
        sa.Column("amendment_approval_id", sa.Uuid(), nullable=True),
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
            "currency IS NULL OR currency ~ '^[A-Z]{3}$'",
            name=op.f("ck_incentive_claims_currency_format"),
        ),
        sa.CheckConstraint(
            "programme_code ~ '^[A-Z][A-Z0-9_]{1,47}$'",
            name=op.f("ck_incentive_claims_programme_format"),
        ),
        sa.CheckConstraint(
            "status IN ('eligible', 'blocked', 'claimed', 'sanctioned', 'received', 'rejected', 'expired')",
            name=op.f("ck_incentive_claims_status_valid"),
        ),
        sa.CheckConstraint(
            "claimed_amount IS NULL OR claimed_amount >= 0",
            name=op.f("ck_incentive_claims_claimed_amount_non_negative"),
        ),
        sa.CheckConstraint(
            "currency IS NOT NULL OR (expected_amount IS NULL AND claimed_amount IS NULL AND received_amount IS NULL)",
            name=op.f("ck_incentive_claims_amounts_have_currency"),
        ),
        sa.CheckConstraint(
            "expected_amount IS NULL OR expected_amount >= 0",
            name=op.f("ck_incentive_claims_expected_amount_non_negative"),
        ),
        sa.CheckConstraint(
            "received_amount IS NULL OR received_amount >= 0",
            name=op.f("ck_incentive_claims_received_amount_non_negative"),
        ),
        sa.ForeignKeyConstraint(
            ["amendment_approval_id"],
            ["approvals.id"],
            name=op.f("fk_incentive_claims_amendment_approval_id_approvals"),
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["broker_party_id"],
            ["parties.id"],
            name=op.f("fk_incentive_claims_broker_party_id_parties"),
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["invoice_id"],
            ["invoices.id"],
            name=op.f("fk_incentive_claims_invoice_id_invoices"),
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["shipment_id"],
            ["shipments.id"],
            name=op.f("fk_incentive_claims_shipment_id_shipments"),
            ondelete="RESTRICT",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_incentive_claims")),
    )
    op.create_index(
        op.f("ix_incentive_claims_shipment_id"), "incentive_claims", ["shipment_id"], unique=False
    )
    op.create_index(
        "ix_incentive_claims_status", "incentive_claims", ["tenant_id", "status"], unique=False
    )
    op.create_index(
        op.f("ix_incentive_claims_tenant_id"), "incentive_claims", ["tenant_id"], unique=False
    )
    op.create_index(
        "uq_incentive_claims_shipment_programme",
        "incentive_claims",
        ["tenant_id", "shipment_id", "programme_code"],
        unique=True,
    )
    op.create_table(
        "payment_allocations",
        sa.Column("payment_id", sa.Uuid(), nullable=False),
        sa.Column("invoice_id", sa.Uuid(), nullable=False),
        sa.Column("amount", sa.Numeric(precision=18, scale=4), nullable=False),
        sa.Column("invoice_amount", sa.Numeric(precision=18, scale=4), nullable=False),
        sa.Column("bank_charges", sa.Numeric(precision=18, scale=4), nullable=False),
        sa.Column("fx_rate", sa.Numeric(precision=18, scale=8), nullable=True),
        sa.Column("fx_rate_date", sa.Date(), nullable=True),
        sa.Column("fx_rate_id", sa.Uuid(), nullable=True),
        sa.Column("method", sa.String(length=16), nullable=False),
        sa.Column("confidence", sa.Numeric(precision=5, scale=4), nullable=True),
        sa.Column("reasons", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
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
            "method IN ('confirmed', 'auto')", name=op.f("ck_payment_allocations_method_valid")
        ),
        sa.CheckConstraint(
            "(fx_rate IS NULL) = (fx_rate_date IS NULL)",
            name=op.f("ck_payment_allocations_fx_rate_has_date"),
        ),
        sa.CheckConstraint("amount > 0", name=op.f("ck_payment_allocations_amount_positive")),
        sa.CheckConstraint(
            "bank_charges >= 0", name=op.f("ck_payment_allocations_bank_charges_non_negative")
        ),
        sa.CheckConstraint(
            "confidence IS NULL OR (confidence >= 0 AND confidence <= 1)",
            name=op.f("ck_payment_allocations_confidence_range"),
        ),
        sa.CheckConstraint(
            "fx_rate IS NULL OR fx_rate > 0", name=op.f("ck_payment_allocations_fx_rate_positive")
        ),
        sa.CheckConstraint(
            "invoice_amount > 0", name=op.f("ck_payment_allocations_invoice_amount_positive")
        ),
        sa.ForeignKeyConstraint(
            ["fx_rate_id"],
            ["fx_rates.id"],
            name=op.f("fk_payment_allocations_fx_rate_id_fx_rates"),
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["invoice_id"],
            ["invoices.id"],
            name=op.f("fk_payment_allocations_invoice_id_invoices"),
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["payment_id"],
            ["payments_received.id"],
            name=op.f("fk_payment_allocations_payment_id_payments_received"),
            ondelete="RESTRICT",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_payment_allocations")),
    )
    op.create_index(
        op.f("ix_payment_allocations_invoice_id"),
        "payment_allocations",
        ["invoice_id"],
        unique=False,
    )
    op.create_index(
        op.f("ix_payment_allocations_payment_id"),
        "payment_allocations",
        ["payment_id"],
        unique=False,
    )
    op.create_index(
        op.f("ix_payment_allocations_tenant_id"), "payment_allocations", ["tenant_id"], unique=False
    )
    op.create_table(
        "payment_reminders",
        sa.Column("invoice_id", sa.Uuid(), nullable=False),
        sa.Column("tone", sa.String(length=16), nullable=False),
        sa.Column("days_overdue", sa.Integer(), nullable=False),
        sa.Column("drafted_on", sa.Date(), nullable=False),
        sa.Column("approval_id", sa.Uuid(), nullable=True),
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
            "tone IN ('courtesy', 'friendly', 'firm', 'final')",
            name=op.f("ck_payment_reminders_tone_valid"),
        ),
        sa.ForeignKeyConstraint(
            ["approval_id"],
            ["approvals.id"],
            name=op.f("fk_payment_reminders_approval_id_approvals"),
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["invoice_id"],
            ["invoices.id"],
            name=op.f("fk_payment_reminders_invoice_id_invoices"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_payment_reminders")),
    )
    op.create_index(
        op.f("ix_payment_reminders_invoice_id"), "payment_reminders", ["invoice_id"], unique=False
    )
    op.create_index(
        op.f("ix_payment_reminders_tenant_id"), "payment_reminders", ["tenant_id"], unique=False
    )
    op.create_table(
        "realisation_records",
        sa.Column("pack_code", sa.String(length=8), nullable=False),
        sa.Column("invoice_id", sa.Uuid(), nullable=False),
        sa.Column("payment_id", sa.Uuid(), nullable=False),
        sa.Column("allocation_id", sa.Uuid(), nullable=False),
        sa.Column("shipment_id", sa.Uuid(), nullable=True),
        sa.Column("currency", sa.String(length=3), nullable=False),
        sa.Column("amount", sa.Numeric(precision=18, scale=4), nullable=False),
        sa.Column("realised_on", sa.Date(), nullable=False),
        sa.Column("current_stage", sa.String(length=48), nullable=False),
        sa.Column("status", sa.String(length=16), nullable=False),
        sa.Column("timeline", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column("deadline", sa.Date(), nullable=True),
        sa.Column("declaration_ref", sa.String(length=64), nullable=True),
        sa.Column("declaration_date", sa.Date(), nullable=True),
        sa.Column("filing_draft", postgresql.JSONB(astext_type=sa.Text()), nullable=True),
        sa.Column("completed_at", sa.DateTime(timezone=True), nullable=True),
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
            "currency ~ '^[A-Z]{3}$'", name=op.f("ck_realisation_records_currency_format")
        ),
        sa.CheckConstraint(
            "current_stage ~ '^[a-z][a-z0-9_]{1,47}$'",
            name=op.f("ck_realisation_records_stage_format"),
        ),
        sa.CheckConstraint(
            "status IN ('open', 'complete')", name=op.f("ck_realisation_records_status_valid")
        ),
        sa.CheckConstraint("amount > 0", name=op.f("ck_realisation_records_amount_positive")),
        sa.ForeignKeyConstraint(
            ["allocation_id"],
            ["payment_allocations.id"],
            name=op.f("fk_realisation_records_allocation_id_payment_allocations"),
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["invoice_id"],
            ["invoices.id"],
            name=op.f("fk_realisation_records_invoice_id_invoices"),
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["payment_id"],
            ["payments_received.id"],
            name=op.f("fk_realisation_records_payment_id_payments_received"),
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["shipment_id"],
            ["shipments.id"],
            name=op.f("fk_realisation_records_shipment_id_shipments"),
            ondelete="RESTRICT",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_realisation_records")),
    )
    op.create_index(
        op.f("ix_realisation_records_invoice_id"),
        "realisation_records",
        ["invoice_id"],
        unique=False,
    )
    op.create_index(
        "ix_realisation_records_status",
        "realisation_records",
        ["tenant_id", "status", "current_stage"],
        unique=False,
    )
    op.create_index(
        op.f("ix_realisation_records_tenant_id"), "realisation_records", ["tenant_id"], unique=False
    )
    op.create_index(
        "uq_realisation_records_allocation", "realisation_records", ["allocation_id"], unique=True
    )

    for table in TENANT_TABLES:
        for statement in tenant_rls_sql(table):
            op.execute(statement)


def downgrade() -> None:
    for table in reversed(TENANT_TABLES):
        op.drop_table(table)

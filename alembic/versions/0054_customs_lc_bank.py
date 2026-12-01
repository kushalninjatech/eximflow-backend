"""customs, letters of credit and bank: broker jobs, declarations, LC links/scrutiny, bank bills

Revision ID: 0054
Revises: 0040
Create Date: 2026-12-01

ADRs 0098-0101 (phase C4).
- New tenant tables (forced RLS): `customs_jobs`, `customs_job_charges`, `customs_checklists`,
  `customs_declarations`, `customs_declaration_lines`, `customs_declaration_events`, `lc_links`,
  `lc_scrutiny_items`, `bank_submissions`, `bank_submission_shipments`,
  `bank_submission_documents`, `bank_discrepancies`.
- `letters_of_credit`: status `cancelled`, `status_reason`, `status_changed_at`,
  `scrutiny_version`; `raw_text` nullable (an LC entered by hand has no MT700).
- Record subjects gain `customs_declaration` and `bank_submission` (comments, file links,
  interactions). The CHECKs are extended from what the database has, not from a frozen list, so
  this migration composes with other branches that add subjects from the same parent.
- Document type `CUSTOMS_CHECKLIST` (the broker's draft declaration).
"""

from __future__ import annotations

import re
from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

from app.db.rls import tenant_rls_sql

revision: str = "0054"
down_revision: str | None = "0040"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

# Parents first (create order); dropped in reverse.
NEW_TABLES = (
    "customs_declarations",
    "customs_jobs",
    "bank_submissions",
    "customs_checklists",
    "customs_declaration_events",
    "customs_declaration_lines",
    "customs_job_charges",
    "lc_links",
    "lc_scrutiny_items",
    "bank_discrepancies",
    "bank_submission_documents",
    "bank_submission_shipments",
)
NEW_SUBJECTS = ("customs_declaration", "bank_submission")
SUBJECT_TABLES = ("comments", "file_links", "interactions")
LC_STATUSES_0014 = (
    "draft_received",
    "received",
    "under_review",
    "amendment_requested",
    "accepted",
    "utilized",
    "expired",
    "closed",
)
LC_STATUSES = (*LC_STATUSES_0014, "cancelled")

CHECKLIST_TYPE = """
INSERT INTO document_types
  (code, name, category, default_issuer_role, we_generate, directions, expected_fields,
   pack_code, description, sort_order, is_active)
VALUES
  ('CUSTOMS_CHECKLIST', 'Customs broker checklist', 'customs', 'customs_broker', false,
   ARRAY['export', 'import']::varchar[],
   ARRAY['customs.declaration_number', 'invoice.number', 'invoice.amount', 'invoice.currency',
         'goods.hs_code', 'goods.packages_count', 'goods.gross_weight_kg']::varchar[],
   '_global', 'The broker''s draft of the declaration, sent for the exporter''s review', 905,
   true)
ON CONFLICT (code) DO NOTHING
"""


def upgrade() -> None:
    op.create_table(
        "customs_declarations",
        sa.Column("shipment_id", sa.Uuid(), nullable=False),
        sa.Column("country", sa.String(length=2), nullable=False),
        sa.Column("type_code", sa.String(length=32), nullable=False),
        sa.Column("trade_direction", sa.String(length=8), nullable=False),
        sa.Column("status", sa.String(length=16), nullable=False),
        sa.Column("status_since", sa.DateTime(timezone=True), nullable=False),
        sa.Column("number", sa.String(length=35), nullable=True),
        sa.Column("declaration_date", sa.Date(), nullable=True),
        sa.Column("customs_office", sa.String(length=16), nullable=True),
        sa.Column("value_basis", sa.String(length=16), nullable=True),
        sa.Column("currency", sa.String(length=3), nullable=True),
        sa.Column("value", sa.Numeric(precision=18, scale=4), nullable=True),
        sa.Column("exchange_rate", sa.Numeric(precision=18, scale=6), nullable=True),
        sa.Column("base_currency", sa.String(length=3), nullable=False),
        sa.Column("base_value", sa.Numeric(precision=18, scale=4), nullable=True),
        sa.Column("data", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column("cleared_on", sa.Date(), nullable=True),
        sa.Column("exited_on", sa.Date(), nullable=True),
        sa.Column("exit_ref", sa.String(length=64), nullable=True),
        sa.Column("cancel_reason", sa.Text(), nullable=True),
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
            "(status = 'cancelled') = (cancel_reason IS NOT NULL)",
            name=op.f("ck_customs_declarations_cancel_has_reason"),
        ),
        sa.CheckConstraint(
            "base_currency ~ '^[A-Z]{3}$'", name=op.f("ck_customs_declarations_base_currency_iso")
        ),
        sa.CheckConstraint(
            "country ~ '^[A-Z]{2}$'", name=op.f("ck_customs_declarations_country_iso")
        ),
        sa.CheckConstraint(
            "currency IS NULL OR currency ~ '^[A-Z]{3}$'",
            name=op.f("ck_customs_declarations_currency_iso"),
        ),
        sa.CheckConstraint(
            "jsonb_typeof(data) = 'object'", name=op.f("ck_customs_declarations_data_object")
        ),
        sa.CheckConstraint(
            "status = 'draft' OR status = 'cancelled' OR (number IS NOT NULL AND declaration_date IS NOT NULL)",
            name=op.f("ck_customs_declarations_filed_has_number"),
        ),
        sa.CheckConstraint(
            "status IN ('draft', 'filed', 'cleared', 'completed', 'cancelled')",
            name=op.f("ck_customs_declarations_status_valid"),
        ),
        sa.CheckConstraint(
            "trade_direction IN ('export', 'import')",
            name=op.f("ck_customs_declarations_trade_direction_valid"),
        ),
        sa.CheckConstraint(
            "base_value IS NULL OR base_value >= 0",
            name=op.f("ck_customs_declarations_base_value_not_negative"),
        ),
        sa.CheckConstraint(
            "exchange_rate IS NULL OR exchange_rate > 0",
            name=op.f("ck_customs_declarations_exchange_rate_positive"),
        ),
        sa.CheckConstraint(
            "value IS NULL OR currency IS NOT NULL",
            name=op.f("ck_customs_declarations_value_has_currency"),
        ),
        sa.CheckConstraint(
            "value IS NULL OR value >= 0", name=op.f("ck_customs_declarations_value_not_negative")
        ),
        sa.ForeignKeyConstraint(
            ["shipment_id"],
            ["shipments.id"],
            name=op.f("fk_customs_declarations_shipment_id_shipments"),
            ondelete="RESTRICT",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_customs_declarations")),
    )
    op.create_index(
        "ix_customs_declarations_shipment",
        "customs_declarations",
        ["tenant_id", "shipment_id"],
        unique=False,
    )
    op.create_index(
        "ix_customs_declarations_status",
        "customs_declarations",
        ["tenant_id", "status", "type_code"],
        unique=False,
    )
    op.create_index(
        op.f("ix_customs_declarations_tenant_id"),
        "customs_declarations",
        ["tenant_id"],
        unique=False,
    )
    op.create_index(
        "uq_customs_declarations_number",
        "customs_declarations",
        ["tenant_id", "country", "type_code", "number", "declaration_date"],
        unique=True,
        postgresql_where=sa.text("number IS NOT NULL AND status <> 'cancelled'"),
    )
    op.create_table(
        "customs_jobs",
        sa.Column("shipment_id", sa.Uuid(), nullable=False),
        sa.Column("broker_id", sa.Uuid(), nullable=True),
        sa.Column("broker_job_ref", sa.String(length=64), nullable=True),
        sa.Column("documents_sent", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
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
            "jsonb_typeof(documents_sent) = 'array'",
            name=op.f("ck_customs_jobs_documents_sent_array"),
        ),
        sa.ForeignKeyConstraint(
            ["broker_id"],
            ["parties.id"],
            name=op.f("fk_customs_jobs_broker_id_parties"),
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["shipment_id"],
            ["shipments.id"],
            name=op.f("fk_customs_jobs_shipment_id_shipments"),
            ondelete="RESTRICT",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_customs_jobs")),
    )
    op.create_index(op.f("ix_customs_jobs_broker_id"), "customs_jobs", ["broker_id"], unique=False)
    op.create_index(op.f("ix_customs_jobs_tenant_id"), "customs_jobs", ["tenant_id"], unique=False)
    op.create_index(
        "uq_customs_jobs_shipment", "customs_jobs", ["tenant_id", "shipment_id"], unique=True
    )
    op.create_table(
        "bank_submissions",
        sa.Column("ref", sa.String(length=40), nullable=False),
        sa.Column("route", sa.String(length=16), nullable=False),
        sa.Column("lc_id", sa.Uuid(), nullable=True),
        sa.Column("bank_id", sa.Uuid(), nullable=False),
        sa.Column("credit_account_id", sa.Uuid(), nullable=True),
        sa.Column("counterparty_bank", sa.Text(), nullable=True),
        sa.Column("drawee_id", sa.Uuid(), nullable=True),
        sa.Column("currency", sa.String(length=3), nullable=False),
        sa.Column("amount", sa.Numeric(precision=18, scale=4), nullable=False),
        sa.Column("tenor_days", sa.Integer(), nullable=False),
        sa.Column("tenor_text", sa.String(length=120), nullable=True),
        sa.Column("status", sa.String(length=16), nullable=False),
        sa.Column("status_since", sa.DateTime(timezone=True), nullable=False),
        sa.Column("status_reason", sa.Text(), nullable=True),
        sa.Column("submitted_on", sa.Date(), nullable=True),
        sa.Column("bank_reference", sa.String(length=64), nullable=True),
        sa.Column("forwarded_on", sa.Date(), nullable=True),
        sa.Column("acceptance_date", sa.Date(), nullable=True),
        sa.Column("maturity_date", sa.Date(), nullable=True),
        sa.Column("acceptance_ref", sa.String(length=64), nullable=True),
        sa.Column("settled_on", sa.Date(), nullable=True),
        sa.Column("settled_amount", sa.Numeric(precision=18, scale=4), nullable=True),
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
            "(route = 'lc') = (lc_id IS NOT NULL)", name=op.f("ck_bank_submissions_lc_route_has_lc")
        ),
        sa.CheckConstraint(
            "currency ~ '^[A-Z]{3}$'", name=op.f("ck_bank_submissions_currency_iso")
        ),
        sa.CheckConstraint(
            "route IN ('lc', 'dp', 'da', 'direct')", name=op.f("ck_bank_submissions_route_valid")
        ),
        sa.CheckConstraint(
            "status IN ('draft', 'submitted', 'forwarded', 'accepted', 'settled', 'refused', 'cancelled')",
            name=op.f("ck_bank_submissions_status_valid"),
        ),
        sa.CheckConstraint(
            "status NOT IN ('refused', 'cancelled') OR status_reason IS NOT NULL",
            name=op.f("ck_bank_submissions_end_has_reason"),
        ),
        sa.CheckConstraint(
            "(acceptance_date IS NULL) = (maturity_date IS NULL)",
            name=op.f("ck_bank_submissions_acceptance_has_maturity"),
        ),
        sa.CheckConstraint("amount > 0", name=op.f("ck_bank_submissions_amount_positive")),
        sa.CheckConstraint(
            "maturity_date IS NULL OR acceptance_date IS NULL OR maturity_date >= acceptance_date",
            name=op.f("ck_bank_submissions_maturity_after_acceptance"),
        ),
        sa.CheckConstraint(
            "settled_amount IS NULL OR settled_amount >= 0",
            name=op.f("ck_bank_submissions_settled_not_negative"),
        ),
        sa.CheckConstraint(
            "tenor_days BETWEEN 0 AND 3650", name=op.f("ck_bank_submissions_tenor_range")
        ),
        sa.ForeignKeyConstraint(
            ["bank_id"],
            ["parties.id"],
            name=op.f("fk_bank_submissions_bank_id_parties"),
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["credit_account_id"],
            ["company_bank_accounts.id"],
            name=op.f("fk_bank_submissions_credit_account_id_company_bank_accounts"),
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["drawee_id"],
            ["parties.id"],
            name=op.f("fk_bank_submissions_drawee_id_parties"),
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["lc_id"],
            ["letters_of_credit.id"],
            name=op.f("fk_bank_submissions_lc_id_letters_of_credit"),
            ondelete="RESTRICT",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_bank_submissions")),
    )
    op.create_index(
        op.f("ix_bank_submissions_bank_id"), "bank_submissions", ["bank_id"], unique=False
    )
    op.create_index(op.f("ix_bank_submissions_lc_id"), "bank_submissions", ["lc_id"], unique=False)
    op.create_index(
        "ix_bank_submissions_status",
        "bank_submissions",
        ["tenant_id", "status", "maturity_date"],
        unique=False,
    )
    op.create_index(
        op.f("ix_bank_submissions_tenant_id"), "bank_submissions", ["tenant_id"], unique=False
    )
    op.create_index(
        "uq_bank_submissions_ref", "bank_submissions", ["tenant_id", "ref"], unique=True
    )
    op.create_table(
        "customs_checklists",
        sa.Column("job_id", sa.Uuid(), nullable=False),
        sa.Column("version_no", sa.Integer(), nullable=False),
        sa.Column("document_id", sa.Uuid(), nullable=False),
        sa.Column("status", sa.String(length=16), nullable=False),
        sa.Column("note", sa.Text(), nullable=True),
        sa.Column("corrections", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column("decided_by", sa.Uuid(), nullable=True),
        sa.Column("decided_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("decision_note", sa.Text(), nullable=True),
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
            "(status IN ('approved', 'returned')) = (decided_at IS NOT NULL)",
            name=op.f("ck_customs_checklists_decided_has_time"),
        ),
        sa.CheckConstraint(
            "jsonb_typeof(corrections) = 'array'",
            name=op.f("ck_customs_checklists_corrections_array"),
        ),
        sa.CheckConstraint(
            "status <> 'returned' OR jsonb_array_length(corrections) > 0",
            name=op.f("ck_customs_checklists_returned_has_corrections"),
        ),
        sa.CheckConstraint(
            "status IN ('pending', 'approved', 'returned', 'superseded')",
            name=op.f("ck_customs_checklists_status_valid"),
        ),
        sa.CheckConstraint("version_no >= 1", name=op.f("ck_customs_checklists_version_positive")),
        sa.ForeignKeyConstraint(
            ["document_id"],
            ["documents.id"],
            name=op.f("fk_customs_checklists_document_id_documents"),
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["job_id"],
            ["customs_jobs.id"],
            name=op.f("fk_customs_checklists_job_id_customs_jobs"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_customs_checklists")),
    )
    op.create_index(
        op.f("ix_customs_checklists_document_id"),
        "customs_checklists",
        ["document_id"],
        unique=False,
    )
    op.create_index(
        op.f("ix_customs_checklists_job_id"), "customs_checklists", ["job_id"], unique=False
    )
    op.create_index(
        op.f("ix_customs_checklists_tenant_id"), "customs_checklists", ["tenant_id"], unique=False
    )
    op.create_index(
        "uq_customs_checklists_version", "customs_checklists", ["job_id", "version_no"], unique=True
    )
    op.create_table(
        "customs_declaration_events",
        sa.Column("declaration_id", sa.Uuid(), nullable=False),
        sa.Column("kind", sa.String(length=32), nullable=False),
        sa.Column("effect", sa.String(length=16), nullable=False),
        sa.Column("occurred_on", sa.Date(), nullable=False),
        sa.Column("ref", sa.String(length=64), nullable=True),
        sa.Column("note", sa.Text(), nullable=True),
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
            "effect IN ('cleared', 'exited', 'amended')",
            name=op.f("ck_customs_declaration_events_effect_valid"),
        ),
        sa.ForeignKeyConstraint(
            ["declaration_id"],
            ["customs_declarations.id"],
            name=op.f("fk_customs_declaration_events_declaration_id_customs_declarations"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_customs_declaration_events")),
    )
    op.create_index(
        op.f("ix_customs_declaration_events_declaration_id"),
        "customs_declaration_events",
        ["declaration_id"],
        unique=False,
    )
    op.create_index(
        op.f("ix_customs_declaration_events_tenant_id"),
        "customs_declaration_events",
        ["tenant_id"],
        unique=False,
    )
    op.create_table(
        "customs_declaration_lines",
        sa.Column("declaration_id", sa.Uuid(), nullable=False),
        sa.Column("line_no", sa.Integer(), nullable=False),
        sa.Column("description", sa.Text(), nullable=False),
        sa.Column("tariff_code", sa.String(length=16), nullable=True),
        sa.Column("quantity", sa.Numeric(precision=18, scale=4), nullable=True),
        sa.Column("quantity_unit", sa.String(length=8), nullable=True),
        sa.Column("value", sa.Numeric(precision=18, scale=4), nullable=True),
        sa.Column("product_id", sa.Uuid(), nullable=True),
        sa.Column("data", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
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
            "jsonb_typeof(data) = 'object'", name=op.f("ck_customs_declaration_lines_data_object")
        ),
        sa.CheckConstraint(
            "(quantity IS NULL) = (quantity_unit IS NULL)",
            name=op.f("ck_customs_declaration_lines_quantity_has_unit"),
        ),
        sa.CheckConstraint(
            "line_no >= 1", name=op.f("ck_customs_declaration_lines_line_no_positive")
        ),
        sa.CheckConstraint(
            "quantity IS NULL OR quantity >= 0",
            name=op.f("ck_customs_declaration_lines_quantity_not_negative"),
        ),
        sa.CheckConstraint(
            "value IS NULL OR value >= 0",
            name=op.f("ck_customs_declaration_lines_value_not_negative"),
        ),
        sa.ForeignKeyConstraint(
            ["declaration_id"],
            ["customs_declarations.id"],
            name=op.f("fk_customs_declaration_lines_declaration_id_customs_declarations"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["product_id"],
            ["products.id"],
            name=op.f("fk_customs_declaration_lines_product_id_products"),
            ondelete="RESTRICT",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_customs_declaration_lines")),
    )
    op.create_index(
        op.f("ix_customs_declaration_lines_product_id"),
        "customs_declaration_lines",
        ["product_id"],
        unique=False,
    )
    op.create_index(
        op.f("ix_customs_declaration_lines_tenant_id"),
        "customs_declaration_lines",
        ["tenant_id"],
        unique=False,
    )
    op.create_index(
        "uq_customs_declaration_lines_no",
        "customs_declaration_lines",
        ["declaration_id", "line_no"],
        unique=True,
    )
    op.create_table(
        "customs_job_charges",
        sa.Column("job_id", sa.Uuid(), nullable=False),
        sa.Column("position", sa.Integer(), nullable=False),
        sa.Column("description", sa.String(length=200), nullable=False),
        sa.Column("currency", sa.String(length=3), nullable=False),
        sa.Column("amount", sa.Numeric(precision=18, scale=4), nullable=False),
        sa.Column("tax_amount", sa.Numeric(precision=18, scale=4), nullable=True),
        sa.Column("invoice_ref", sa.String(length=64), nullable=True),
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
            "currency ~ '^[A-Z]{3}$'", name=op.f("ck_customs_job_charges_currency_iso")
        ),
        sa.CheckConstraint("amount >= 0", name=op.f("ck_customs_job_charges_amount_not_negative")),
        sa.CheckConstraint(
            "tax_amount IS NULL OR tax_amount >= 0",
            name=op.f("ck_customs_job_charges_tax_not_negative"),
        ),
        sa.ForeignKeyConstraint(
            ["job_id"],
            ["customs_jobs.id"],
            name=op.f("fk_customs_job_charges_job_id_customs_jobs"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_customs_job_charges")),
    )
    op.create_index(
        op.f("ix_customs_job_charges_tenant_id"), "customs_job_charges", ["tenant_id"], unique=False
    )
    op.create_index(
        "uq_customs_job_charges_position",
        "customs_job_charges",
        ["job_id", "position"],
        unique=True,
    )
    op.create_table(
        "lc_links",
        sa.Column("lc_id", sa.Uuid(), nullable=False),
        sa.Column("link_type", sa.String(length=16), nullable=False),
        sa.Column("sales_order_id", sa.Uuid(), nullable=True),
        sa.Column("shipment_id", sa.Uuid(), nullable=True),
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
            "(link_type = 'sales_order' AND sales_order_id IS NOT NULL AND shipment_id IS NULL) OR (link_type = 'shipment' AND shipment_id IS NOT NULL AND sales_order_id IS NULL)",
            name=op.f("ck_lc_links_one_target"),
        ),
        sa.CheckConstraint(
            "link_type IN ('sales_order', 'shipment')", name=op.f("ck_lc_links_link_type_valid")
        ),
        sa.ForeignKeyConstraint(
            ["lc_id"],
            ["letters_of_credit.id"],
            name=op.f("fk_lc_links_lc_id_letters_of_credit"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["sales_order_id"],
            ["sales_orders.id"],
            name=op.f("fk_lc_links_sales_order_id_sales_orders"),
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["shipment_id"],
            ["shipments.id"],
            name=op.f("fk_lc_links_shipment_id_shipments"),
            ondelete="RESTRICT",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_lc_links")),
    )
    op.create_index(op.f("ix_lc_links_lc_id"), "lc_links", ["lc_id"], unique=False)
    op.create_index(
        op.f("ix_lc_links_sales_order_id"), "lc_links", ["sales_order_id"], unique=False
    )
    op.create_index(op.f("ix_lc_links_shipment_id"), "lc_links", ["shipment_id"], unique=False)
    op.create_index(op.f("ix_lc_links_tenant_id"), "lc_links", ["tenant_id"], unique=False)
    op.create_index(
        "uq_lc_links_sales_order",
        "lc_links",
        ["lc_id", "sales_order_id"],
        unique=True,
        postgresql_where=sa.text("archived_at IS NULL AND sales_order_id IS NOT NULL"),
    )
    op.create_index(
        "uq_lc_links_shipment",
        "lc_links",
        ["lc_id", "shipment_id"],
        unique=True,
        postgresql_where=sa.text("archived_at IS NULL AND shipment_id IS NOT NULL"),
    )
    op.create_table(
        "lc_scrutiny_items",
        sa.Column("lc_id", sa.Uuid(), nullable=False),
        sa.Column("clause_key", sa.String(length=16), nullable=False),
        sa.Column("decision", sa.String(length=16), nullable=False),
        sa.Column("comment", sa.Text(), nullable=True),
        sa.Column("proposed_text", sa.Text(), nullable=True),
        sa.Column("clause_text", sa.Text(), nullable=False),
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
            "decision IN ('ok', 'amend', 'accept_risk')",
            name=op.f("ck_lc_scrutiny_items_decision_valid"),
        ),
        sa.ForeignKeyConstraint(
            ["lc_id"],
            ["letters_of_credit.id"],
            name=op.f("fk_lc_scrutiny_items_lc_id_letters_of_credit"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_lc_scrutiny_items")),
        sa.UniqueConstraint("lc_id", "clause_key", name="uq_lc_scrutiny_items_clause"),
    )
    op.create_index(
        op.f("ix_lc_scrutiny_items_lc_id"), "lc_scrutiny_items", ["lc_id"], unique=False
    )
    op.create_index(
        op.f("ix_lc_scrutiny_items_tenant_id"), "lc_scrutiny_items", ["tenant_id"], unique=False
    )
    op.create_table(
        "bank_discrepancies",
        sa.Column("submission_id", sa.Uuid(), nullable=False),
        sa.Column("raised_on", sa.Date(), nullable=False),
        sa.Column("description", sa.Text(), nullable=False),
        sa.Column("document_type_code", sa.String(length=32), nullable=True),
        sa.Column("status", sa.String(length=16), nullable=False),
        sa.Column("resolution_note", sa.Text(), nullable=True),
        sa.Column("resolved_on", sa.Date(), nullable=True),
        sa.Column("fee_amount", sa.Numeric(precision=18, scale=4), nullable=True),
        sa.Column("fee_currency", sa.String(length=3), nullable=True),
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
            "(status IN ('corrected', 'waived', 'refused')) = (resolved_on IS NOT NULL)",
            name=op.f("ck_bank_discrepancies_resolved_has_date"),
        ),
        sa.CheckConstraint(
            "fee_currency IS NULL OR fee_currency ~ '^[A-Z]{3}$'",
            name=op.f("ck_bank_discrepancies_fee_currency_iso"),
        ),
        sa.CheckConstraint(
            "status IN ('open', 'waiver_sought', 'corrected', 'waived', 'refused')",
            name=op.f("ck_bank_discrepancies_status_valid"),
        ),
        sa.CheckConstraint(
            "(fee_amount IS NULL) = (fee_currency IS NULL)",
            name=op.f("ck_bank_discrepancies_fee_has_currency"),
        ),
        sa.CheckConstraint(
            "fee_amount IS NULL OR fee_amount >= 0",
            name=op.f("ck_bank_discrepancies_fee_not_negative"),
        ),
        sa.ForeignKeyConstraint(
            ["submission_id"],
            ["bank_submissions.id"],
            name=op.f("fk_bank_discrepancies_submission_id_bank_submissions"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_bank_discrepancies")),
    )
    op.create_index(
        op.f("ix_bank_discrepancies_submission_id"),
        "bank_discrepancies",
        ["submission_id"],
        unique=False,
    )
    op.create_index(
        op.f("ix_bank_discrepancies_tenant_id"), "bank_discrepancies", ["tenant_id"], unique=False
    )
    op.create_table(
        "bank_submission_documents",
        sa.Column("submission_id", sa.Uuid(), nullable=False),
        sa.Column("document_id", sa.Uuid(), nullable=False),
        sa.Column("position", sa.Integer(), nullable=False),
        sa.Column("originals", sa.Integer(), nullable=True),
        sa.Column("copies", sa.Integer(), nullable=True),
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
            "copies IS NULL OR copies >= 0",
            name=op.f("ck_bank_submission_documents_copies_not_negative"),
        ),
        sa.CheckConstraint(
            "originals IS NULL OR originals >= 0",
            name=op.f("ck_bank_submission_documents_originals_not_negative"),
        ),
        sa.ForeignKeyConstraint(
            ["document_id"],
            ["documents.id"],
            name=op.f("fk_bank_submission_documents_document_id_documents"),
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["submission_id"],
            ["bank_submissions.id"],
            name=op.f("fk_bank_submission_documents_submission_id_bank_submissions"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_bank_submission_documents")),
    )
    op.create_index(
        op.f("ix_bank_submission_documents_document_id"),
        "bank_submission_documents",
        ["document_id"],
        unique=False,
    )
    op.create_index(
        op.f("ix_bank_submission_documents_tenant_id"),
        "bank_submission_documents",
        ["tenant_id"],
        unique=False,
    )
    op.create_index(
        "uq_bank_submission_documents",
        "bank_submission_documents",
        ["submission_id", "document_id"],
        unique=True,
    )
    op.create_table(
        "bank_submission_shipments",
        sa.Column("submission_id", sa.Uuid(), nullable=False),
        sa.Column("shipment_id", sa.Uuid(), nullable=False),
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
        sa.ForeignKeyConstraint(
            ["shipment_id"],
            ["shipments.id"],
            name=op.f("fk_bank_submission_shipments_shipment_id_shipments"),
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["submission_id"],
            ["bank_submissions.id"],
            name=op.f("fk_bank_submission_shipments_submission_id_bank_submissions"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_bank_submission_shipments")),
    )
    op.create_index(
        op.f("ix_bank_submission_shipments_shipment_id"),
        "bank_submission_shipments",
        ["shipment_id"],
        unique=False,
    )
    op.create_index(
        op.f("ix_bank_submission_shipments_tenant_id"),
        "bank_submission_shipments",
        ["tenant_id"],
        unique=False,
    )
    op.create_index(
        "uq_bank_submission_shipments",
        "bank_submission_shipments",
        ["submission_id", "shipment_id"],
        unique=True,
    )
    for table in NEW_TABLES:
        for statement in tenant_rls_sql(table):
            op.execute(statement)

    op.add_column("letters_of_credit", sa.Column("status_reason", sa.Text(), nullable=True))
    op.add_column(
        "letters_of_credit",
        sa.Column("status_changed_at", sa.DateTime(timezone=True), nullable=True),
    )
    op.add_column(
        "letters_of_credit",
        sa.Column("scrutiny_version", sa.Integer(), server_default=sa.text("0"), nullable=False),
    )
    op.alter_column("letters_of_credit", "raw_text", existing_type=sa.TEXT(), nullable=True)
    _check("letters_of_credit", "ck_letters_of_credit_status_valid", "status", LC_STATUSES)

    for table in SUBJECT_TABLES:
        current = _subject_values(table)
        _subject_check(table, (*current, *(s for s in NEW_SUBJECTS if s not in current)))
    op.execute(CHECKLIST_TYPE)


def _subject_values(table: str) -> tuple[str, ...]:
    """The subject kinds the table's CHECK allows today (whatever migrations ran before)."""
    definition = (
        op.get_bind()
        .execute(
            sa.text(
                "SELECT pg_get_constraintdef(oid) FROM pg_constraint "
                "WHERE conname = :name AND conrelid = CAST(:table AS regclass)"
            ),
            {"name": f"ck_{table}_subject_type_valid", "table": table},
        )
        .scalar_one()
    )
    return tuple(re.findall(r"'([a-z_]+)'", str(definition)))


def _subject_check(table: str, values: Sequence[str]) -> None:
    _check(table, f"ck_{table}_subject_type_valid", "subject_type", values)


def _check(table: str, name: str, column: str, values: Sequence[str]) -> None:
    allowed = ", ".join(f"'{v}'" for v in values)
    op.execute(f"ALTER TABLE {table} DROP CONSTRAINT {name}")
    op.execute(f"ALTER TABLE {table} ADD CONSTRAINT {name} CHECK ({column} IN ({allowed}))")


def _unforced(table: str, statement: str) -> None:
    """Run a statement over every tenant's rows: FORCE ROW LEVEL SECURITY hides them even from the
    owner, so lift it for this one statement (same transaction) and put it back."""
    op.execute(f"ALTER TABLE {table} NO FORCE ROW LEVEL SECURITY")
    op.execute(statement)
    op.execute(f"ALTER TABLE {table} FORCE ROW LEVEL SECURITY")


def downgrade() -> None:
    # Kept while documents of the type exist (forced RLS hides them from this role, so the
    # foreign key decides), as migration 0024 does for LC_COVER.
    op.execute(
        "DO $$ BEGIN DELETE FROM document_types WHERE code = 'CUSTOMS_CHECKLIST'; "
        "EXCEPTION WHEN foreign_key_violation THEN NULL; END $$"
    )
    # What was recorded about declarations and bank bills goes with them.
    gone = ", ".join(f"'{s}'" for s in NEW_SUBJECTS)
    for table in SUBJECT_TABLES:
        _unforced(table, f"DELETE FROM {table} WHERE subject_type IN ({gone})")
        current = _subject_values(table)
        _subject_check(table, tuple(v for v in current if v not in NEW_SUBJECTS))
    _unforced("tasks", f"DELETE FROM tasks WHERE record_type IN ({gone})")

    # Cancelled LCs become closed (0014 has no cancelled); hand-entered LCs get an empty MT700.
    _unforced(
        "letters_of_credit",
        "UPDATE letters_of_credit SET status = 'closed' WHERE status = 'cancelled'",
    )
    _unforced(
        "letters_of_credit", "UPDATE letters_of_credit SET raw_text = '' WHERE raw_text IS NULL"
    )
    _check("letters_of_credit", "ck_letters_of_credit_status_valid", "status", LC_STATUSES_0014)
    op.alter_column("letters_of_credit", "raw_text", existing_type=sa.TEXT(), nullable=False)
    op.drop_column("letters_of_credit", "scrutiny_version")
    op.drop_column("letters_of_credit", "status_changed_at")
    op.drop_column("letters_of_credit", "status_reason")

    for table in reversed(NEW_TABLES):
        op.drop_table(table)

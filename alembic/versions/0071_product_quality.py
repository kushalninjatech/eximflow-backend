"""product quality: specifications, certificates and SDS, approved suppliers, inspections and
certificates of analysis

Revision ID: 0071
Revises: 0121
Create Date: 2026-12-02

ADRs 0133-0135. Tables generated from the models, then edited by hand.

- New tenant tables (forced RLS): `product_specs`, `product_spec_parameters`,
  `product_certificates`, `product_suppliers`, `inspections`, `inspection_results`.
- `inspections.lot_id` / `goods_receipt_id` reference buy-stock's `lots` and `goods_receipts`
  (migration 0073 runs first since integration; lots are reversed, never deleted: RESTRICT).
- `generated_documents.inspection_id`: a certificate of analysis is drafted from an inspection; the
  `has_subject` CHECK is read and extended with it.
- Shared CHECK lists are read from the live constraint and extended (never rewritten from a fixed
  list), so this migration composes with others that add values from the same parent; the
  downgrade removes only its own values:
  - compose document types gain `COA` (templates, generated documents);
  - record subjects gain `product_certificate` and `inspection` (comments, file links,
    interactions, outbound messages, message templates).
- Global registries: canonical row fields `coa.*` (a CoA's results table) and document types for
  product certificates (`HALAL`, `KOSHER_CERT`, `GMP_CERT`, `ISO_CERT`, `ORGANIC_CERT`,
  `REACH_CONF`, `FDA_REG`, `KC_CERT`, `CE_DOC`; the codes the starter rule packs already name);
  `COA` becomes a type EximFlow generates.

FORCE ROW LEVEL SECURITY hides rows even from the owner, so the downgrade's deletes lift it for
their statement inside the migration's transaction and put it back.
"""

from __future__ import annotations

import re
from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

from app.db.rls import tenant_rls_sql

revision: str = "0071"
down_revision: str | None = "0121"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

NEW_TABLES = (
    "product_specs",
    "product_spec_parameters",
    "product_certificates",
    "product_suppliers",
    "inspections",
    "inspection_results",
)
COMPOSE_TYPE = "COA"
COMPOSE_TYPE_TABLES = ("document_templates", "generated_documents")
NEW_SUBJECTS = ("product_certificate", "inspection")
SUBJECT_TABLES = ("comments", "file_links", "interactions", "outbound_messages")
NULLABLE_SUBJECT_TABLES = ("message_templates",)
HAS_SUBJECT = "ck_generated_documents_has_subject"

# (key, label, data_type, normalizer, sort_order): one row per line of a CoA's results table.
CANONICAL_FIELDS = (
    ("coa.parameter", "Parameter", "text", "upper_collapse_ws", 2010),
    ("coa.method", "Test method", "text", "upper_collapse_ws", 2020),
    ("coa.unit", "Unit", "text", None, 2030),
    ("coa.specification", "Specification", "text", None, 2040),
    ("coa.result", "Result", "text", None, 2050),
)
_CERT_FIELDS = ("certificate.number", "certificate.issue_date", "certificate.issuer")
# (code, name, description, sort_order)
DOCUMENT_TYPES = (
    ("HALAL", "Halal certificate", "Product or site halal certification", 412),
    ("KOSHER_CERT", "Kosher certificate", "Product or site kosher certification", 414),
    ("GMP_CERT", "GMP certificate", "Good manufacturing practice certificate of a site", 416),
    ("ISO_CERT", "ISO management system certificate", "ISO 9001, 22000, 14001 and similar", 418),
    ("ORGANIC_CERT", "Organic certificate", "An operator's organic certification", 420),
    (
        "REACH_CONF",
        "REACH registration confirmation",
        "Registration of a substance under REACH by the EU importer or only representative",
        422,
    ),
    ("FDA_REG", "FDA registration", "Food or drug facility registration with the US FDA", 424),
    ("KC_CERT", "KC safety confirmation", "Korean safety certification of a product model", 426),
    ("CE_DOC", "CE declaration of conformity", "A product's declaration of conformity", 428),
)


def _live(table: str, name: str) -> str:
    return str(
        op.get_bind()
        .execute(
            sa.text(
                "SELECT pg_get_constraintdef(oid) FROM pg_constraint "
                "WHERE conname = :name AND conrelid = CAST(:table AS regclass)"
            ),
            {"name": name, "table": table},
        )
        .scalar_one()
    )


def _values(table: str, column: str) -> list[str]:
    """The values the column's CHECK allows today, in order."""
    definition = _live(table, f"ck_{table}_{column}_valid")
    return list(dict.fromkeys(re.findall(r"'([^']+)'", definition)))


def _set(table: str, column: str, values: Sequence[str], *, nullable: bool = False) -> None:
    name = f"ck_{table}_{column}_valid"
    allowed = ", ".join(f"'{v}'" for v in values)
    expr = f"{column} IN ({allowed})"
    if nullable:
        expr = f"{column} IS NULL OR {expr}"
    op.execute(f"ALTER TABLE {table} DROP CONSTRAINT {name}")
    op.execute(f"ALTER TABLE {table} ADD CONSTRAINT {name} CHECK ({expr})")


def _unforced(table: str, statement: str) -> None:
    op.execute(f"ALTER TABLE {table} NO FORCE ROW LEVEL SECURITY")
    op.execute(statement)
    op.execute(f"ALTER TABLE {table} FORCE ROW LEVEL SECURITY")


def _timestamps() -> list[sa.Column[object]]:
    return [
        sa.Column(
            "created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
        sa.Column(
            "updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
    ]


def _audit() -> list[sa.Column[object]]:
    return [
        sa.Column("created_by", sa.Uuid(), nullable=True),
        sa.Column("updated_by", sa.Uuid(), nullable=True),
    ]


def _ids() -> list[sa.Column[object]]:
    return [
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("tenant_id", sa.Uuid(), nullable=False),
    ]


def _measure(name: str) -> sa.Column[object]:
    return sa.Column(name, sa.Numeric(precision=24, scale=10), nullable=True)


def _index(table: str, column: str) -> None:
    op.create_index(op.f(f"ix_{table}_{column}"), table, [column], unique=False)


def upgrade() -> None:
    # ------------------------------------------------------------------ specifications
    op.create_table(
        "product_specs",
        sa.Column("product_id", sa.Uuid(), nullable=False),
        sa.Column("grade", sa.String(length=100), nullable=False),
        sa.Column("revision", sa.Integer(), nullable=False),
        sa.Column("title", sa.String(length=200), nullable=True),
        sa.Column("status", sa.String(length=16), nullable=False),
        sa.Column("effective_from", sa.Date(), nullable=True),
        sa.Column("effective_to", sa.Date(), nullable=True),
        sa.Column("based_on_id", sa.Uuid(), nullable=True),
        sa.Column("notes", sa.Text(), nullable=True),
        sa.Column("activated_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("activated_by", sa.Uuid(), nullable=True),
        *_ids(),
        *_timestamps(),
        *_audit(),
        sa.Column("archived_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("version", sa.Integer(), nullable=False),
        sa.CheckConstraint(
            "status = 'draft' OR effective_from IS NOT NULL",
            name=op.f("ck_product_specs_frozen_has_effective_from"),
        ),
        sa.CheckConstraint(
            "status IN ('draft', 'active', 'superseded')",
            name=op.f("ck_product_specs_status_valid"),
        ),
        sa.CheckConstraint(
            "effective_to IS NULL OR effective_from IS NULL OR effective_from <= effective_to",
            name=op.f("ck_product_specs_effective_order"),
        ),
        sa.CheckConstraint(
            "length(btrim(grade)) >= 1", name=op.f("ck_product_specs_grade_not_blank")
        ),
        sa.CheckConstraint("revision >= 1", name=op.f("ck_product_specs_revision_positive")),
        sa.ForeignKeyConstraint(
            ["based_on_id"],
            ["product_specs.id"],
            name=op.f("fk_product_specs_based_on_id_product_specs"),
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["product_id"],
            ["products.id"],
            name=op.f("fk_product_specs_product_id_products"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_product_specs")),
        sa.UniqueConstraint(
            "tenant_id", "product_id", "grade", "revision", name="uq_product_specs_revision"
        ),
    )
    _index("product_specs", "product_id")
    _index("product_specs", "tenant_id")
    op.create_index(
        "uq_product_specs_active",
        "product_specs",
        ["tenant_id", "product_id", "grade"],
        unique=True,
        postgresql_where=sa.text("status = 'active' AND archived_at IS NULL"),
    )

    op.create_table(
        "product_spec_parameters",
        sa.Column("spec_id", sa.Uuid(), nullable=False),
        sa.Column("position", sa.Integer(), nullable=False),
        sa.Column("name", sa.String(length=200), nullable=False),
        sa.Column("method", sa.String(length=200), nullable=True),
        sa.Column("kind", sa.String(length=16), nullable=False),
        sa.Column("unit", sa.String(length=20), nullable=True),
        _measure("min_value"),
        _measure("max_value"),
        sa.Column("min_inclusive", sa.Boolean(), nullable=False),
        sa.Column("max_inclusive", sa.Boolean(), nullable=False),
        _measure("target_value"),
        _measure("typical_value"),
        sa.Column("round_to", sa.Integer(), nullable=True),
        sa.Column(
            "accepted_values",
            postgresql.ARRAY(sa.String(length=200)),
            server_default=sa.text("'{}'"),
            nullable=False,
        ),
        sa.Column("required", sa.Boolean(), nullable=False),
        sa.Column("notes", sa.Text(), nullable=True),
        *_ids(),
        *_timestamps(),
        sa.CheckConstraint(
            "kind = 'numeric' OR (min_value IS NULL AND max_value IS NULL AND target_value IS NULL"
            " AND typical_value IS NULL AND round_to IS NULL)",
            name=op.f("ck_product_spec_parameters_text_has_no_limits"),
        ),
        sa.CheckConstraint(
            "kind = 'text' OR cardinality(accepted_values) = 0",
            name=op.f("ck_product_spec_parameters_numeric_has_no_answers"),
        ),
        sa.CheckConstraint(
            "kind IN ('numeric', 'text')", name=op.f("ck_product_spec_parameters_kind_valid")
        ),
        sa.CheckConstraint(
            "length(btrim(name)) >= 1", name=op.f("ck_product_spec_parameters_name_not_blank")
        ),
        sa.CheckConstraint(
            "min_value IS NULL OR max_value IS NULL OR min_value <= max_value",
            name=op.f("ck_product_spec_parameters_limits_order"),
        ),
        sa.CheckConstraint(
            "position >= 0", name=op.f("ck_product_spec_parameters_position_non_negative")
        ),
        sa.CheckConstraint(
            "round_to IS NULL OR round_to BETWEEN 0 AND 8",
            name=op.f("ck_product_spec_parameters_round_to_range"),
        ),
        sa.ForeignKeyConstraint(
            ["spec_id"],
            ["product_specs.id"],
            name=op.f("fk_product_spec_parameters_spec_id_product_specs"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_product_spec_parameters")),
        sa.UniqueConstraint("spec_id", "name", name="uq_product_spec_parameters_name"),
        sa.UniqueConstraint("spec_id", "position", name="uq_product_spec_parameters_position"),
    )
    _index("product_spec_parameters", "spec_id")
    _index("product_spec_parameters", "tenant_id")

    # ------------------------------------------------------------------ certificates and SDS
    op.create_table(
        "product_certificates",
        sa.Column("product_id", sa.Uuid(), nullable=False),
        sa.Column("certificate_type", sa.String(length=32), nullable=False),
        sa.Column("name", sa.String(length=200), nullable=False),
        sa.Column("number", sa.String(length=100), nullable=True),
        sa.Column("issuer_party_id", sa.Uuid(), nullable=True),
        sa.Column("issuer_name", sa.String(length=300), nullable=True),
        sa.Column("scope", sa.Text(), nullable=True),
        sa.Column("issued_on", sa.Date(), nullable=True),
        sa.Column("valid_from", sa.Date(), nullable=True),
        sa.Column("valid_to", sa.Date(), nullable=True),
        sa.Column(
            "markets",
            postgresql.ARRAY(sa.String(length=8)),
            server_default=sa.text("'{}'"),
            nullable=False,
        ),
        sa.Column("revision", sa.String(length=40), nullable=True),
        sa.Column("language", sa.String(length=2), nullable=True),
        sa.Column("document_id", sa.Uuid(), nullable=True),
        sa.Column("notes", sa.Text(), nullable=True),
        *_ids(),
        *_timestamps(),
        *_audit(),
        sa.Column("archived_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("version", sa.Integer(), nullable=False),
        sa.CheckConstraint(
            "certificate_type IN ('halal', 'kosher', 'gmp', 'iso', 'organic', "
            "'reach_registration', 'fda_registration', 'kc', 'ce', 'sds', 'other')",
            name=op.f("ck_product_certificates_certificate_type_valid"),
        ),
        sa.CheckConstraint(
            "language IS NULL OR language ~ '^[a-z]{2}$'",
            name=op.f("ck_product_certificates_language_format"),
        ),
        sa.CheckConstraint(
            "length(btrim(name)) >= 1", name=op.f("ck_product_certificates_name_not_blank")
        ),
        sa.CheckConstraint(
            "valid_from IS NULL OR valid_to IS NULL OR valid_from <= valid_to",
            name=op.f("ck_product_certificates_validity_order"),
        ),
        sa.ForeignKeyConstraint(
            ["document_id"],
            ["documents.id"],
            name=op.f("fk_product_certificates_document_id_documents"),
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["issuer_party_id"],
            ["parties.id"],
            name=op.f("fk_product_certificates_issuer_party_id_parties"),
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["product_id"],
            ["products.id"],
            name=op.f("fk_product_certificates_product_id_products"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_product_certificates")),
    )
    _index("product_certificates", "document_id")
    op.create_index(
        "ix_product_certificates_expiry",
        "product_certificates",
        ["tenant_id", "valid_to"],
        unique=False,
        postgresql_where=sa.text("archived_at IS NULL AND valid_to IS NOT NULL"),
    )
    _index("product_certificates", "issuer_party_id")
    op.create_index(
        "ix_product_certificates_product",
        "product_certificates",
        ["tenant_id", "product_id", "certificate_type"],
        unique=False,
    )
    _index("product_certificates", "product_id")
    _index("product_certificates", "tenant_id")

    # ------------------------------------------------------------------ approved suppliers
    op.create_table(
        "product_suppliers",
        sa.Column("product_id", sa.Uuid(), nullable=False),
        sa.Column("supplier_id", sa.Uuid(), nullable=False),
        sa.Column("supplier_product_code", sa.String(length=100), nullable=True),
        sa.Column("supplier_product_name", sa.String(length=300), nullable=True),
        sa.Column("last_price", sa.Numeric(precision=18, scale=4), nullable=True),
        sa.Column("last_price_currency", sa.String(length=3), nullable=True),
        sa.Column("last_price_unit", sa.String(length=8), nullable=True),
        sa.Column("last_price_on", sa.Date(), nullable=True),
        sa.Column("lead_time_days", sa.Integer(), nullable=True),
        sa.Column("moq", sa.Numeric(precision=18, scale=4), nullable=True),
        sa.Column("moq_unit", sa.String(length=8), nullable=True),
        sa.Column("approval_status", sa.String(length=16), nullable=False),
        sa.Column("approved_on", sa.Date(), nullable=True),
        sa.Column("approved_by", sa.Uuid(), nullable=True),
        sa.Column("preferred", sa.Boolean(), nullable=False),
        sa.Column("notes", sa.Text(), nullable=True),
        *_ids(),
        *_timestamps(),
        *_audit(),
        sa.Column("archived_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("version", sa.Integer(), nullable=False),
        sa.CheckConstraint(
            "approval_status IN ('pending', 'approved', 'conditional', 'suspended', 'rejected')",
            name=op.f("ck_product_suppliers_approval_status_valid"),
        ),
        sa.CheckConstraint(
            "approval_status NOT IN ('approved', 'conditional') OR approved_on IS NOT NULL",
            name=op.f("ck_product_suppliers_approved_has_date"),
        ),
        sa.CheckConstraint(
            "last_price_currency IS NULL OR last_price_currency ~ '^[A-Z]{3}$'",
            name=op.f("ck_product_suppliers_last_price_currency_format"),
        ),
        sa.CheckConstraint(
            "(last_price IS NULL) = (last_price_currency IS NULL)"
            " AND (last_price IS NULL) = (last_price_unit IS NULL)",
            name=op.f("ck_product_suppliers_last_price_complete"),
        ),
        sa.CheckConstraint(
            "(moq IS NULL) = (moq_unit IS NULL)", name=op.f("ck_product_suppliers_moq_has_unit")
        ),
        sa.CheckConstraint(
            "last_price IS NULL OR last_price >= 0",
            name=op.f("ck_product_suppliers_last_price_not_negative"),
        ),
        sa.CheckConstraint(
            "lead_time_days IS NULL OR lead_time_days BETWEEN 0 AND 3650",
            name=op.f("ck_product_suppliers_lead_time_range"),
        ),
        sa.CheckConstraint(
            "moq IS NULL OR moq > 0", name=op.f("ck_product_suppliers_moq_positive")
        ),
        sa.ForeignKeyConstraint(
            ["product_id"],
            ["products.id"],
            name=op.f("fk_product_suppliers_product_id_products"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["supplier_id"],
            ["parties.id"],
            name=op.f("fk_product_suppliers_supplier_id_parties"),
            ondelete="RESTRICT",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_product_suppliers")),
    )
    _index("product_suppliers", "product_id")
    _index("product_suppliers", "supplier_id")
    _index("product_suppliers", "tenant_id")
    op.create_index(
        "uq_product_suppliers_live",
        "product_suppliers",
        ["tenant_id", "product_id", "supplier_id"],
        unique=True,
        postgresql_where=sa.text("archived_at IS NULL"),
    )
    op.create_index(
        "uq_product_suppliers_preferred",
        "product_suppliers",
        ["tenant_id", "product_id"],
        unique=True,
        postgresql_where=sa.text("preferred AND archived_at IS NULL"),
    )

    # ------------------------------------------------------------------ inspections
    op.create_table(
        "inspections",
        sa.Column("ref", sa.String(length=64), nullable=False),
        sa.Column("product_id", sa.Uuid(), nullable=False),
        sa.Column("spec_id", sa.Uuid(), nullable=False),
        sa.Column("inspection_type", sa.String(length=16), nullable=False),
        sa.Column("results_source", sa.String(length=16), nullable=False),
        sa.Column("status", sa.String(length=16), nullable=False),
        sa.Column("outcome", sa.String(length=16), nullable=False),
        sa.Column("disposition", sa.String(length=16), nullable=True),
        sa.Column("disposition_reason", sa.Text(), nullable=True),
        sa.Column("inspected_on", sa.Date(), nullable=False),
        sa.Column("agency_party_id", sa.Uuid(), nullable=True),
        sa.Column("inspector_name", sa.String(length=200), nullable=True),
        sa.Column("batch_number", sa.String(length=100), nullable=True),
        sa.Column("manufactured_on", sa.Date(), nullable=True),
        sa.Column("expires_on", sa.Date(), nullable=True),
        sa.Column("quantity", sa.Numeric(precision=18, scale=4), nullable=True),
        sa.Column("quantity_unit", sa.String(length=8), nullable=True),
        sa.Column("sample_reference", sa.String(length=100), nullable=True),
        sa.Column("purchase_order_id", sa.Uuid(), nullable=True),
        sa.Column("purchase_order_line_id", sa.Uuid(), nullable=True),
        sa.Column("shipment_id", sa.Uuid(), nullable=True),
        sa.Column("shipment_line_id", sa.Uuid(), nullable=True),
        sa.Column("lot_id", sa.Uuid(), nullable=True),
        sa.Column("goods_receipt_id", sa.Uuid(), nullable=True),
        sa.Column("supplier_coa_document_id", sa.Uuid(), nullable=True),
        sa.Column("notes", sa.Text(), nullable=True),
        sa.Column("completed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("completed_by", sa.Uuid(), nullable=True),
        sa.Column("cancelled_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("cancel_reason", sa.Text(), nullable=True),
        *_ids(),
        *_timestamps(),
        *_audit(),
        sa.Column("version", sa.Integer(), nullable=False),
        sa.CheckConstraint(
            "disposition IS NULL OR disposition IN ('accepted', 'rejected', 'on_hold')",
            name=op.f("ck_inspections_disposition_valid"),
        ),
        sa.CheckConstraint(
            "inspection_type IN ('incoming', 'pre_shipment', 'production', 'retest')",
            name=op.f("ck_inspections_inspection_type_valid"),
        ),
        sa.CheckConstraint(
            "outcome IN ('pass', 'fail', 'incomplete')", name=op.f("ck_inspections_outcome_valid")
        ),
        sa.CheckConstraint(
            "results_source IN ('internal_lab', 'third_party', 'supplier_coa')",
            name=op.f("ck_inspections_results_source_valid"),
        ),
        sa.CheckConstraint(
            "status <> 'cancelled' OR cancel_reason IS NOT NULL",
            name=op.f("ck_inspections_cancelled_has_reason"),
        ),
        sa.CheckConstraint(
            "status <> 'completed' OR completed_at IS NOT NULL",
            name=op.f("ck_inspections_completed_has_time"),
        ),
        sa.CheckConstraint(
            "status IN ('draft', 'completed', 'cancelled')",
            name=op.f("ck_inspections_status_valid"),
        ),
        sa.CheckConstraint(
            "(quantity IS NULL) = (quantity_unit IS NULL)",
            name=op.f("ck_inspections_quantity_has_unit"),
        ),
        sa.CheckConstraint(
            "manufactured_on IS NULL OR expires_on IS NULL OR manufactured_on <= expires_on",
            name=op.f("ck_inspections_shelf_life_order"),
        ),
        sa.CheckConstraint(
            "purchase_order_line_id IS NULL OR purchase_order_id IS NOT NULL",
            name=op.f("ck_inspections_po_line_has_po"),
        ),
        sa.CheckConstraint(
            "quantity IS NULL OR quantity > 0", name=op.f("ck_inspections_quantity_positive")
        ),
        sa.CheckConstraint(
            "shipment_line_id IS NULL OR shipment_id IS NOT NULL",
            name=op.f("ck_inspections_shipment_line_has_shipment"),
        ),
        sa.ForeignKeyConstraint(
            ["agency_party_id"],
            ["parties.id"],
            name=op.f("fk_inspections_agency_party_id_parties"),
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["goods_receipt_id"],
            ["goods_receipts.id"],
            name=op.f("fk_inspections_goods_receipt_id_goods_receipts"),
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["lot_id"],
            ["lots.id"],
            name=op.f("fk_inspections_lot_id_lots"),
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["product_id"],
            ["products.id"],
            name=op.f("fk_inspections_product_id_products"),
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["purchase_order_id"],
            ["purchase_orders.id"],
            name=op.f("fk_inspections_purchase_order_id_purchase_orders"),
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["purchase_order_line_id"],
            ["purchase_order_lines.id"],
            name=op.f("fk_inspections_purchase_order_line_id_purchase_order_lines"),
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["shipment_id"],
            ["shipments.id"],
            name=op.f("fk_inspections_shipment_id_shipments"),
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["shipment_line_id"],
            ["shipment_lines.id"],
            name=op.f("fk_inspections_shipment_line_id_shipment_lines"),
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["spec_id"],
            ["product_specs.id"],
            name=op.f("fk_inspections_spec_id_product_specs"),
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["supplier_coa_document_id"],
            ["documents.id"],
            name=op.f("fk_inspections_supplier_coa_document_id_documents"),
            ondelete="SET NULL",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_inspections")),
        sa.UniqueConstraint("tenant_id", "ref", name="uq_inspections_tenant_ref"),
    )
    _index("inspections", "agency_party_id")
    op.create_index(
        "ix_inspections_goods_receipt",
        "inspections",
        ["tenant_id", "goods_receipt_id"],
        unique=False,
        postgresql_where=sa.text("goods_receipt_id IS NOT NULL"),
    )
    op.create_index(
        "ix_inspections_lot",
        "inspections",
        ["tenant_id", "lot_id"],
        unique=False,
        postgresql_where=sa.text("lot_id IS NOT NULL"),
    )
    op.create_index(
        "ix_inspections_product",
        "inspections",
        ["tenant_id", "product_id", "inspected_on"],
        unique=False,
    )
    _index("inspections", "product_id")
    op.create_index(
        "ix_inspections_purchase_order",
        "inspections",
        ["tenant_id", "purchase_order_id"],
        unique=False,
    )
    _index("inspections", "purchase_order_line_id")
    op.create_index(
        "ix_inspections_shipment", "inspections", ["tenant_id", "shipment_id"], unique=False
    )
    _index("inspections", "shipment_line_id")
    _index("inspections", "spec_id")
    op.create_index(
        "ix_inspections_status",
        "inspections",
        ["tenant_id", "status", "inspected_on"],
        unique=False,
    )
    _index("inspections", "supplier_coa_document_id")
    _index("inspections", "tenant_id")

    op.create_table(
        "inspection_results",
        sa.Column("inspection_id", sa.Uuid(), nullable=False),
        sa.Column("spec_parameter_id", sa.Uuid(), nullable=False),
        sa.Column("result_text", sa.String(length=200), nullable=False),
        sa.Column("result_unit", sa.String(length=20), nullable=True),
        _measure("result_value"),
        sa.Column("outcome", sa.String(length=16), nullable=False),
        sa.Column("outcome_reason", sa.String(length=40), nullable=True),
        sa.Column("source", sa.String(length=16), nullable=False),
        sa.Column("document_id", sa.Uuid(), nullable=True),
        sa.Column("document_field_id", sa.Uuid(), nullable=True),
        sa.Column("needs_review", sa.Boolean(), nullable=False),
        sa.Column("reviewed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("reviewed_by", sa.Uuid(), nullable=True),
        sa.Column("remarks", sa.Text(), nullable=True),
        *_ids(),
        *_timestamps(),
        *_audit(),
        sa.CheckConstraint(
            "outcome IN ('pass', 'fail', 'reported', 'not_evaluated')",
            name=op.f("ck_inspection_results_outcome_valid"),
        ),
        sa.CheckConstraint(
            "source IN ('manual', 'document', 'ai')",
            name=op.f("ck_inspection_results_source_valid"),
        ),
        sa.CheckConstraint(
            "length(btrim(result_text)) >= 1", name=op.f("ck_inspection_results_result_not_blank")
        ),
        sa.ForeignKeyConstraint(
            ["document_field_id"],
            ["document_fields.id"],
            name=op.f("fk_inspection_results_document_field_id_document_fields"),
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["document_id"],
            ["documents.id"],
            name=op.f("fk_inspection_results_document_id_documents"),
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["inspection_id"],
            ["inspections.id"],
            name=op.f("fk_inspection_results_inspection_id_inspections"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["spec_parameter_id"],
            ["product_spec_parameters.id"],
            name=op.f("fk_inspection_results_spec_parameter_id_product_spec_parameters"),
            ondelete="RESTRICT",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_inspection_results")),
        sa.UniqueConstraint(
            "inspection_id", "spec_parameter_id", name="uq_inspection_results_parameter"
        ),
    )
    _index("inspection_results", "inspection_id")
    _index("inspection_results", "spec_parameter_id")
    _index("inspection_results", "tenant_id")

    for table in NEW_TABLES:
        for statement in tenant_rls_sql(table):
            op.execute(statement)

    # ------------------------------------------------------------------ certificate of analysis
    op.add_column("generated_documents", sa.Column("inspection_id", sa.Uuid(), nullable=True))
    op.create_index(
        "ix_generated_documents_inspection",
        "generated_documents",
        ["tenant_id", "inspection_id"],
        unique=False,
    )
    op.create_foreign_key(
        op.f("fk_generated_documents_inspection_id_inspections"),
        "generated_documents",
        "inspections",
        ["inspection_id"],
        ["id"],
        ondelete="CASCADE",
    )
    subject = _live("generated_documents", HAS_SUBJECT).removeprefix("CHECK ")
    if "inspection_id" not in subject:
        op.execute(f"ALTER TABLE generated_documents DROP CONSTRAINT {HAS_SUBJECT}")
        op.execute(
            f"ALTER TABLE generated_documents ADD CONSTRAINT {HAS_SUBJECT} "
            f"CHECK ({subject} OR inspection_id IS NOT NULL)"
        )
    for table in COMPOSE_TYPE_TABLES:
        current = _values(table, "document_type_code")
        if COMPOSE_TYPE not in current:
            _set(table, "document_type_code", [*current, COMPOSE_TYPE])

    # ------------------------------------------------------------------ record subjects
    for table in (*SUBJECT_TABLES, *NULLABLE_SUBJECT_TABLES):
        current = _values(table, "subject_type")
        _set(
            table,
            "subject_type",
            [*current, *(s for s in NEW_SUBJECTS if s not in current)],
            nullable=table in NULLABLE_SUBJECT_TABLES,
        )

    # ------------------------------------------------------------------ global registries
    for key, label, data_type, normalizer, order in CANONICAL_FIELDS:
        op.execute(
            sa.text(
                "INSERT INTO canonical_fields (key, label, data_type, normalizer, master_source,"
                " field_group, is_row_field, is_high_stakes, is_sensitive, sort_order)"
                " VALUES (:key, :label, :data_type, :normalizer, NULL, 'certificate', true, false,"
                " false, :order) ON CONFLICT (key) DO NOTHING"
            ).bindparams(
                key=key, label=label, data_type=data_type, normalizer=normalizer, order=order
            )
        )
    for code, name, description, order in DOCUMENT_TYPES:
        op.execute(
            sa.text(
                "INSERT INTO document_types (code, name, category, default_issuer_role,"
                " we_generate, directions, expected_fields, pack_code, description, sort_order,"
                " is_active) VALUES (:code, :name, 'regulatory', 'certifying_body', false,"
                " ARRAY['export', 'import']::varchar[], CAST(:fields AS varchar[]), '_global',"
                " :description, :order, true) ON CONFLICT (code) DO NOTHING"
            ).bindparams(
                code=code,
                name=name,
                fields=[*_CERT_FIELDS, "goods.description"],
                description=description,
                order=order,
            )
        )
    op.execute("UPDATE document_types SET we_generate = true WHERE code = 'COA'")


def downgrade() -> None:
    op.execute("UPDATE document_types SET we_generate = false WHERE code = 'COA'")
    for code, *_ in reversed(DOCUMENT_TYPES):
        # Kept while documents of the type exist (forced RLS hides them, so the key decides).
        op.execute(
            f"DO $$ BEGIN DELETE FROM document_types WHERE code = '{code}'; "
            "EXCEPTION WHEN foreign_key_violation THEN NULL; END $$"
        )
    _unforced("document_fields", "DELETE FROM document_fields WHERE field_key LIKE 'coa.%'")
    keys = ", ".join(f"'{k}'" for k, *_ in CANONICAL_FIELDS)
    op.execute(f"DELETE FROM canonical_fields WHERE key IN ({keys})")

    # What was recorded about certificates and inspections goes with them.
    subjects = ", ".join(f"'{s}'" for s in NEW_SUBJECTS)
    for table in (*SUBJECT_TABLES, *NULLABLE_SUBJECT_TABLES):
        _unforced(table, f"DELETE FROM {table} WHERE subject_type IN ({subjects})")
        _set(
            table,
            "subject_type",
            [s for s in _values(table, "subject_type") if s not in NEW_SUBJECTS],
            nullable=table in NULLABLE_SUBJECT_TABLES,
        )
    _unforced("tasks", f"DELETE FROM tasks WHERE record_type IN ({subjects})")

    # Certificates of analysis: their drafts and templates, then the type.
    _unforced(
        "generated_documents",
        f"DELETE FROM generated_documents WHERE document_type_code = '{COMPOSE_TYPE}'",
    )
    _unforced(
        "document_templates",
        f"DELETE FROM document_templates WHERE document_type_code = '{COMPOSE_TYPE}'",
    )
    for table in COMPOSE_TYPE_TABLES:
        _set(
            table,
            "document_type_code",
            [v for v in _values(table, "document_type_code") if v != COMPOSE_TYPE],
        )
    subject = _live("generated_documents", HAS_SUBJECT).removeprefix("CHECK ")
    restored = re.sub(r"\s+OR\s+\(?inspection_id IS NOT NULL\)?", "", subject)
    op.execute(f"ALTER TABLE generated_documents DROP CONSTRAINT {HAS_SUBJECT}")
    op.execute(f"ALTER TABLE generated_documents ADD CONSTRAINT {HAS_SUBJECT} CHECK {restored}")
    op.drop_constraint(
        op.f("fk_generated_documents_inspection_id_inspections"),
        "generated_documents",
        type_="foreignkey",
    )
    op.drop_index("ix_generated_documents_inspection", table_name="generated_documents")
    op.drop_column("generated_documents", "inspection_id")

    for table in reversed(NEW_TABLES):
        op.drop_table(table)

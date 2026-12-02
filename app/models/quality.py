"""Product quality (ADRs 0133-0135).

- `ProductSpec` / `ProductSpecParameter`: what a product grade must meet, versioned with effective
  dates. Only drafts change; an active or superseded version is frozen (inspections were judged
  against it). Archived, never deleted (ADR 0074).
- `ProductCertificate`: a certificate (Halal, GMP, ISO, REACH registration...) or safety data sheet
  of a product, with issuer, number, scope, validity and its file (a document).
- `ProductSupplier`: a supplier approved (or not) for a product, with their code, last price,
  lead time and MOQ.
- `Inspection` / `InspectionResult`: a quality check of a batch against one spec version, linked
  to a purchase-order line, a shipment line and optionally a lot or goods receipt (plain UUIDs until
  the stock module adds those tables). A transaction: cancelled with a reason, never archived.
"""

from __future__ import annotations

import uuid
from datetime import date, datetime
from decimal import Decimal

from sqlalchemy import (
    CheckConstraint,
    ForeignKey,
    Index,
    Numeric,
    String,
    Text,
    UniqueConstraint,
    text,
)
from sqlalchemy.dialects.postgresql import ARRAY
from sqlalchemy.orm import Mapped, mapped_column

from app.core.quality_constants import (
    CertificateType,
    Disposition,
    InspectionOutcome,
    InspectionStatus,
    InspectionType,
    ParameterKind,
    ResultOutcome,
    ResultSource,
    ResultsSource,
    SpecStatus,
    SupplierApproval,
)
from app.db.base import (
    ArchiveMixin,
    AuditMixin,
    Base,
    TenantMixin,
    TimestampMixin,
    UUIDPrimaryKeyMixin,
    VersionMixin,
    enum_check,
)

# Analytical values: enough digits for ppb-level limits in percent (0.0000001 %).
Measure = Numeric(24, 10)


class ProductSpec(
    UUIDPrimaryKeyMixin, TenantMixin, TimestampMixin, AuditMixin, ArchiveMixin, VersionMixin, Base
):
    """One version of the specification of a product grade. `version` is the ETag; `revision`
    numbers the versions of a grade (1, 2, 3...)."""

    __tablename__ = "product_specs"
    __table_args__ = (
        enum_check("status", SpecStatus),
        UniqueConstraint(
            "tenant_id", "product_id", "grade", "revision", name="uq_product_specs_revision"
        ),
        # One version in force per product grade.
        Index(
            "uq_product_specs_active",
            "tenant_id",
            "product_id",
            "grade",
            unique=True,
            postgresql_where=text("status = 'active' AND archived_at IS NULL"),
        ),
        CheckConstraint("revision >= 1", name="revision_positive"),
        CheckConstraint("length(btrim(grade)) >= 1", name="grade_not_blank"),
        CheckConstraint(
            "effective_to IS NULL OR effective_from IS NULL OR effective_from <= effective_to",
            name="effective_order",
        ),
        CheckConstraint(
            "status = 'draft' OR effective_from IS NOT NULL", name="frozen_has_effective_from"
        ),
    )

    product_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("products.id", ondelete="CASCADE"), index=True
    )
    grade: Mapped[str] = mapped_column(String(100))
    revision: Mapped[int] = mapped_column(default=1)
    title: Mapped[str | None] = mapped_column(String(200), default=None)
    status: Mapped[str] = mapped_column(String(16), default=SpecStatus.DRAFT)
    # The version applies to inspections dated in [effective_from, effective_to] (inclusive).
    effective_from: Mapped[date | None] = mapped_column(default=None)
    effective_to: Mapped[date | None] = mapped_column(default=None)
    # The version this one was copied from.
    based_on_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("product_specs.id", ondelete="SET NULL"), default=None
    )
    notes: Mapped[str | None] = mapped_column(Text, default=None)
    activated_at: Mapped[datetime | None] = mapped_column(default=None)
    activated_by: Mapped[uuid.UUID | None] = mapped_column(default=None)


class ProductSpecParameter(UUIDPrimaryKeyMixin, TenantMixin, TimestampMixin, Base):
    """One line of a specification (PRD-06): what is tested, how, and the limits."""

    __tablename__ = "product_spec_parameters"
    __table_args__ = (
        enum_check("kind", ParameterKind),
        UniqueConstraint("spec_id", "position", name="uq_product_spec_parameters_position"),
        UniqueConstraint("spec_id", "name", name="uq_product_spec_parameters_name"),
        CheckConstraint("position >= 0", name="position_non_negative"),
        CheckConstraint("length(btrim(name)) >= 1", name="name_not_blank"),
        CheckConstraint(
            "min_value IS NULL OR max_value IS NULL OR min_value <= max_value", name="limits_order"
        ),
        CheckConstraint(
            "kind = 'numeric' OR (min_value IS NULL AND max_value IS NULL AND target_value IS NULL"
            " AND typical_value IS NULL AND round_to IS NULL)",
            name="text_has_no_limits",
        ),
        CheckConstraint(
            "kind = 'text' OR cardinality(accepted_values) = 0", name="numeric_has_no_answers"
        ),
        CheckConstraint("round_to IS NULL OR round_to BETWEEN 0 AND 8", name="round_to_range"),
    )

    spec_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("product_specs.id", ondelete="CASCADE"), index=True
    )
    position: Mapped[int] = mapped_column(default=0)
    name: Mapped[str] = mapped_column(String(200))
    # Test method (ASTM D1209, USP <921>, ISO 6496...).
    method: Mapped[str | None] = mapped_column(String(200), default=None)
    kind: Mapped[str] = mapped_column(String(16), default=ParameterKind.NUMERIC)
    # Unit of the limits as printed on a CoA (%, ppm, mg/kg, °C, Hazen...).
    unit: Mapped[str | None] = mapped_column(String(20), default=None)
    min_value: Mapped[Decimal | None] = mapped_column(Measure, default=None)
    max_value: Mapped[Decimal | None] = mapped_column(Measure, default=None)
    min_inclusive: Mapped[bool] = mapped_column(default=True)
    max_inclusive: Mapped[bool] = mapped_column(default=True)
    target_value: Mapped[Decimal | None] = mapped_column(Measure, default=None)
    typical_value: Mapped[Decimal | None] = mapped_column(Measure, default=None)
    # Results are rounded half up to this many decimals before they are compared (the "rounding
    # rule" many pharmacopoeias use); None compares the value as reported.
    round_to: Mapped[int | None] = mapped_column(default=None)
    # Text parameters: the answers that pass ("Complies", "Clear colourless liquid").
    accepted_values: Mapped[list[str]] = mapped_column(
        ARRAY(String(200)), default=list, server_default=text("'{}'")
    )
    # A required parameter must have a result for the inspection to pass.
    required: Mapped[bool] = mapped_column(default=True)
    notes: Mapped[str | None] = mapped_column(Text, default=None)


class ProductCertificate(
    UUIDPrimaryKeyMixin, TenantMixin, TimestampMixin, AuditMixin, ArchiveMixin, VersionMixin, Base
):
    __tablename__ = "product_certificates"
    __table_args__ = (
        enum_check("certificate_type", CertificateType),
        CheckConstraint(
            "valid_from IS NULL OR valid_to IS NULL OR valid_from <= valid_to",
            name="validity_order",
        ),
        CheckConstraint("length(btrim(name)) >= 1", name="name_not_blank"),
        CheckConstraint("language IS NULL OR language ~ '^[a-z]{2}$'", name="language_format"),
        Index("ix_product_certificates_product", "tenant_id", "product_id", "certificate_type"),
        Index(
            "ix_product_certificates_expiry",
            "tenant_id",
            "valid_to",
            postgresql_where=text("archived_at IS NULL AND valid_to IS NOT NULL"),
        ),
    )

    product_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("products.id", ondelete="CASCADE"), index=True
    )
    certificate_type: Mapped[str] = mapped_column(String(32))
    # "Halal certificate", "ISO 9001:2015", "SDS (EU, REACH Annex II)".
    name: Mapped[str] = mapped_column(String(200))
    number: Mapped[str | None] = mapped_column(String(100), default=None)
    # The certifying body (a party) or its name as printed.
    issuer_party_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("parties.id", ondelete="SET NULL"), default=None, index=True
    )
    issuer_name: Mapped[str | None] = mapped_column(String(300), default=None)
    scope: Mapped[str | None] = mapped_column(Text, default=None)
    issued_on: Mapped[date | None] = mapped_column(default=None)
    valid_from: Mapped[date | None] = mapped_column(default=None)
    # Expiry; None = no expiry stated (an SDS is revised, not expired).
    valid_to: Mapped[date | None] = mapped_column(default=None)
    # Countries (ISO 3166) or regions (EU, GCC...) the certificate is accepted in; empty = any.
    markets: Mapped[list[str]] = mapped_column(
        ARRAY(String(8)), default=list, server_default=text("'{}'")
    )
    # SDS: its revision label and language.
    revision: Mapped[str | None] = mapped_column(String(40), default=None)
    language: Mapped[str | None] = mapped_column(String(2), default=None)
    # The file (a stored document; the certificate outlives a removed link).
    document_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("documents.id", ondelete="SET NULL"), default=None, index=True
    )
    notes: Mapped[str | None] = mapped_column(Text, default=None)


class ProductSupplier(
    UUIDPrimaryKeyMixin, TenantMixin, TimestampMixin, AuditMixin, ArchiveMixin, VersionMixin, Base
):
    __tablename__ = "product_suppliers"
    __table_args__ = (
        enum_check("approval_status", SupplierApproval),
        Index(
            "uq_product_suppliers_live",
            "tenant_id",
            "product_id",
            "supplier_id",
            unique=True,
            postgresql_where=text("archived_at IS NULL"),
        ),
        Index(
            "uq_product_suppliers_preferred",
            "tenant_id",
            "product_id",
            unique=True,
            postgresql_where=text("preferred AND archived_at IS NULL"),
        ),
        CheckConstraint(
            "(last_price IS NULL) = (last_price_currency IS NULL)"
            " AND (last_price IS NULL) = (last_price_unit IS NULL)",
            name="last_price_complete",
        ),
        CheckConstraint("last_price IS NULL OR last_price >= 0", name="last_price_not_negative"),
        CheckConstraint(
            "last_price_currency IS NULL OR last_price_currency ~ '^[A-Z]{3}$'",
            name="last_price_currency_format",
        ),
        CheckConstraint("(moq IS NULL) = (moq_unit IS NULL)", name="moq_has_unit"),
        CheckConstraint("moq IS NULL OR moq > 0", name="moq_positive"),
        CheckConstraint(
            "lead_time_days IS NULL OR lead_time_days BETWEEN 0 AND 3650", name="lead_time_range"
        ),
        CheckConstraint(
            "approval_status NOT IN ('approved', 'conditional') OR approved_on IS NOT NULL",
            name="approved_has_date",
        ),
    )

    product_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("products.id", ondelete="CASCADE"), index=True
    )
    supplier_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("parties.id", ondelete="RESTRICT"), index=True
    )
    supplier_product_code: Mapped[str | None] = mapped_column(String(100), default=None)
    supplier_product_name: Mapped[str | None] = mapped_column(String(300), default=None)
    # What we last paid (a cost, ADR 0025): unit price per `last_price_unit`.
    last_price: Mapped[Decimal | None] = mapped_column(default=None)
    last_price_currency: Mapped[str | None] = mapped_column(String(3), default=None)
    last_price_unit: Mapped[str | None] = mapped_column(String(8), default=None)
    last_price_on: Mapped[date | None] = mapped_column(default=None)
    lead_time_days: Mapped[int | None] = mapped_column(default=None)
    moq: Mapped[Decimal | None] = mapped_column(default=None)
    moq_unit: Mapped[str | None] = mapped_column(String(8), default=None)
    approval_status: Mapped[str] = mapped_column(String(16), default=SupplierApproval.PENDING)
    approved_on: Mapped[date | None] = mapped_column(default=None)
    approved_by: Mapped[uuid.UUID | None] = mapped_column(default=None)
    preferred: Mapped[bool] = mapped_column(default=False)
    notes: Mapped[str | None] = mapped_column(Text, default=None)


class Inspection(UUIDPrimaryKeyMixin, TenantMixin, TimestampMixin, AuditMixin, VersionMixin, Base):
    __tablename__ = "inspections"
    __table_args__ = (
        enum_check("inspection_type", InspectionType),
        enum_check("results_source", ResultsSource),
        enum_check("status", InspectionStatus),
        enum_check("outcome", InspectionOutcome),
        enum_check("disposition", Disposition, nullable=True),
        UniqueConstraint("tenant_id", "ref", name="uq_inspections_tenant_ref"),
        CheckConstraint(
            "purchase_order_line_id IS NULL OR purchase_order_id IS NOT NULL",
            name="po_line_has_po",
        ),
        CheckConstraint(
            "shipment_line_id IS NULL OR shipment_id IS NOT NULL", name="shipment_line_has_shipment"
        ),
        CheckConstraint("(quantity IS NULL) = (quantity_unit IS NULL)", name="quantity_has_unit"),
        CheckConstraint("quantity IS NULL OR quantity > 0", name="quantity_positive"),
        CheckConstraint(
            "manufactured_on IS NULL OR expires_on IS NULL OR manufactured_on <= expires_on",
            name="shelf_life_order",
        ),
        CheckConstraint(
            "status <> 'cancelled' OR cancel_reason IS NOT NULL", name="cancelled_has_reason"
        ),
        CheckConstraint(
            "status <> 'completed' OR completed_at IS NOT NULL", name="completed_has_time"
        ),
        Index("ix_inspections_status", "tenant_id", "status", "inspected_on"),
        Index("ix_inspections_product", "tenant_id", "product_id", "inspected_on"),
        Index("ix_inspections_purchase_order", "tenant_id", "purchase_order_id"),
        Index("ix_inspections_shipment", "tenant_id", "shipment_id"),
        # Seams for the stock module (lots, goods receipts): no foreign keys yet.
        Index(
            "ix_inspections_lot",
            "tenant_id",
            "lot_id",
            postgresql_where=text("lot_id IS NOT NULL"),
        ),
        Index(
            "ix_inspections_goods_receipt",
            "tenant_id",
            "goods_receipt_id",
            postgresql_where=text("goods_receipt_id IS NOT NULL"),
        ),
    )

    ref: Mapped[str] = mapped_column(String(64))
    product_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("products.id", ondelete="RESTRICT"), index=True
    )
    # The spec version the results are judged against (active or superseded, never a draft).
    spec_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("product_specs.id", ondelete="RESTRICT"), index=True
    )
    inspection_type: Mapped[str] = mapped_column(String(16))
    results_source: Mapped[str] = mapped_column(String(16), default=ResultsSource.INTERNAL_LAB)
    status: Mapped[str] = mapped_column(String(16), default=InspectionStatus.DRAFT)
    # Kept current on every write; frozen at completion.
    outcome: Mapped[str] = mapped_column(String(16), default=InspectionOutcome.INCOMPLETE)
    disposition: Mapped[str | None] = mapped_column(String(16), default=None)
    disposition_reason: Mapped[str | None] = mapped_column(Text, default=None)
    inspected_on: Mapped[date]
    # The testing laboratory or inspection agency (a party), when not our own lab.
    agency_party_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("parties.id", ondelete="SET NULL"), default=None, index=True
    )
    inspector_name: Mapped[str | None] = mapped_column(String(200), default=None)
    batch_number: Mapped[str | None] = mapped_column(String(100), default=None)
    manufactured_on: Mapped[date | None] = mapped_column(default=None)
    expires_on: Mapped[date | None] = mapped_column(default=None)
    quantity: Mapped[Decimal | None] = mapped_column(default=None)
    quantity_unit: Mapped[str | None] = mapped_column(String(8), default=None)
    sample_reference: Mapped[str | None] = mapped_column(String(100), default=None)
    # Links. Line rows may be replaced when their order or shipment is edited: the link to the
    # line clears, the link to the header stays.
    purchase_order_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("purchase_orders.id", ondelete="RESTRICT"), default=None
    )
    purchase_order_line_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("purchase_order_lines.id", ondelete="SET NULL"), default=None, index=True
    )
    shipment_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("shipments.id", ondelete="RESTRICT"), default=None
    )
    shipment_line_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("shipment_lines.id", ondelete="SET NULL"), default=None, index=True
    )
    lot_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("lots.id", ondelete="RESTRICT"), default=None
    )
    goods_receipt_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("goods_receipts.id", ondelete="RESTRICT"), default=None
    )
    # A certificate of analysis received from the supplier (or a lab) for this batch.
    supplier_coa_document_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("documents.id", ondelete="SET NULL"), default=None, index=True
    )
    notes: Mapped[str | None] = mapped_column(Text, default=None)
    completed_at: Mapped[datetime | None] = mapped_column(default=None)
    completed_by: Mapped[uuid.UUID | None] = mapped_column(default=None)
    cancelled_at: Mapped[datetime | None] = mapped_column(default=None)
    cancel_reason: Mapped[str | None] = mapped_column(Text, default=None)


class InspectionResult(UUIDPrimaryKeyMixin, TenantMixin, TimestampMixin, AuditMixin, Base):
    """The result for one parameter of the inspection's spec version."""

    __tablename__ = "inspection_results"
    __table_args__ = (
        enum_check("outcome", ResultOutcome),
        enum_check("source", ResultSource),
        UniqueConstraint(
            "inspection_id", "spec_parameter_id", name="uq_inspection_results_parameter"
        ),
        CheckConstraint("length(btrim(result_text)) >= 1", name="result_not_blank"),
    )

    inspection_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("inspections.id", ondelete="CASCADE"), index=True
    )
    spec_parameter_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("product_spec_parameters.id", ondelete="RESTRICT"), index=True
    )
    # As reported: "99.82", "< 0.5", "Complies".
    result_text: Mapped[str] = mapped_column(String(200))
    # Unit of the reported value when it differs from the parameter's (converted before judging).
    result_unit: Mapped[str | None] = mapped_column(String(20), default=None)
    # The reported number (in `result_unit`, else the parameter's unit), when it is one.
    result_value: Mapped[Decimal | None] = mapped_column(Measure, default=None)
    outcome: Mapped[str] = mapped_column(String(16))
    outcome_reason: Mapped[str | None] = mapped_column(String(40), default=None)
    source: Mapped[str] = mapped_column(String(16), default=ResultSource.MANUAL)
    # Evidence: the received document and the field the value came from (ADR 0031).
    document_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("documents.id", ondelete="SET NULL"), default=None
    )
    document_field_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("document_fields.id", ondelete="SET NULL"), default=None
    )
    # An AI-read value waits for a person; confirming or correcting it clears this.
    needs_review: Mapped[bool] = mapped_column(default=False)
    reviewed_at: Mapped[datetime | None] = mapped_column(default=None)
    reviewed_by: Mapped[uuid.UUID | None] = mapped_column(default=None)
    remarks: Mapped[str | None] = mapped_column(Text, default=None)

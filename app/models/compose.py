"""Document drafting: tenant templates and the documents generated from master data (ADR 0052).

A template is Jinja2 source rendered in a sandbox; built-in defaults live in code
(`app/services/compose/builtin/`), so a workspace without templates still drafts every type.
`generated_documents` records how each generated file was made (template, context, checks,
approval) next to the stored `documents` row it produced.
"""

from __future__ import annotations

import uuid
from datetime import date, datetime
from typing import Any

from sqlalchemy import CheckConstraint, ForeignKey, Index, String, Text, text
from sqlalchemy.dialects.postgresql import ARRAY, JSONB
from sqlalchemy.orm import Mapped, mapped_column

from app.core.compose_constants import ComposeDocType, GeneratedStatus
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


class DocumentTemplate(
    UUIDPrimaryKeyMixin,
    TenantMixin,
    TimestampMixin,
    AuditMixin,
    ArchiveMixin,
    VersionMixin,
    Base,
):
    __tablename__ = "document_templates"
    __table_args__ = (
        enum_check("document_type_code", ComposeDocType),
        CheckConstraint("variant ~ '^[a-z0-9][a-z0-9_-]{0,39}$'", name="variant_format"),
        CheckConstraint("locale ~ '^[a-z]{2}(-[A-Z]{2})?$'", name="locale_format"),
        CheckConstraint("length(source) BETWEEN 1 AND 200000", name="source_size"),
        CheckConstraint(
            "(layout IS NULL) = (layout_version IS NULL)", name="layout_version_with_layout"
        ),  # --- #333
        Index(
            "uq_document_templates_key_live",
            "tenant_id",
            "document_type_code",
            "variant",
            "locale",
            unique=True,
            postgresql_where=text("archived_at IS NULL"),
        ),
        # At most one default per type and locale.
        Index(
            "uq_document_templates_default_live",
            "tenant_id",
            "document_type_code",
            "locale",
            unique=True,
            postgresql_where=text("is_default AND archived_at IS NULL"),
        ),
    )

    document_type_code: Mapped[str] = mapped_column(String(32))
    variant: Mapped[str] = mapped_column(String(40), default="standard")
    locale: Mapped[str] = mapped_column(String(8), default="en")
    name: Mapped[str] = mapped_column(String(200))
    description: Mapped[str | None] = mapped_column(Text, default=None)
    # Jinja2 source, rendered in a sandboxed environment with autoescape on.
    source: Mapped[str] = mapped_column(Text)
    # Lines printed in the letterhead (company name, address, registration numbers).
    letterhead_lines: Mapped[list[str]] = mapped_column(ARRAY(String(300)), default=list)
    # An uploaded PNG/JPEG document used as the logo (inlined at render time).
    logo_document_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("documents.id", ondelete="SET NULL"), default=None
    )
    is_default: Mapped[bool] = mapped_column(default=False)
    is_active: Mapped[bool] = mapped_column(default=True)
    # --- #333 layouts: the designer's blocks; when set, `source` is generated from them
    layout: Mapped[dict[str, Any] | None] = mapped_column(JSONB(none_as_null=True), default=None)
    layout_version: Mapped[int | None] = mapped_column(default=None)
    # --- end #333 layouts

    @property
    def source_generated(self) -> bool:
        return self.layout is not None


class GeneratedDocument(UUIDPrimaryKeyMixin, TenantMixin, TimestampMixin, AuditMixin, Base):
    """One generated version of one document (the `documents` row holds the file)."""

    __tablename__ = "generated_documents"
    __table_args__ = (
        enum_check("document_type_code", ComposeDocType),
        enum_check("status", GeneratedStatus),
        CheckConstraint(
            "shipment_id IS NOT NULL OR sales_order_id IS NOT NULL OR quotation_id IS NOT NULL "
            "OR purchase_order_id IS NOT NULL OR inspection_id IS NOT NULL "
            "OR realisation_request_id IS NOT NULL",
            name="has_subject",
        ),
        CheckConstraint("context_sha256 ~ '^[0-9a-f]{64}$'", name="context_sha256_format"),
        CheckConstraint("blocking_count >= 0", name="blocking_count_not_negative"),
        Index("ix_generated_documents_shipment", "tenant_id", "shipment_id", "created_at"),
        Index("ix_generated_documents_sales_order", "tenant_id", "sales_order_id"),
        Index("ix_generated_documents_quotation", "tenant_id", "quotation_id"),
        Index("ix_generated_documents_purchase_order", "tenant_id", "purchase_order_id"),
        Index("ix_generated_documents_inspection", "tenant_id", "inspection_id"),
        Index(
            "ix_generated_documents_realisation_request", "tenant_id", "realisation_request_id"
        ),  # --- #291
        # --- #649 out-of-date documents
        CheckConstraint("cardinality(changed_fields) <= 50", name="changed_fields_max"),
        Index(
            "ix_generated_documents_out_of_date",
            "tenant_id",
            "shipment_id",
            postgresql_where=text("out_of_date"),
        ),
        # --- end #649
    )

    document_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("documents.id", ondelete="CASCADE"), unique=True
    )
    lineage_id: Mapped[uuid.UUID] = mapped_column(index=True)
    document_type_code: Mapped[str] = mapped_column(String(32))
    shipment_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("shipments.id", ondelete="CASCADE"), default=None
    )
    sales_order_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("sales_orders.id", ondelete="CASCADE"), default=None
    )
    # A quotation or a supplier purchase order (ADR 0089).
    quotation_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("quotations.id", ondelete="CASCADE"), default=None
    )
    purchase_order_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("purchase_orders.id", ondelete="CASCADE"), default=None
    )
    # A certificate of analysis drafted from an inspection (ADR 0135).
    inspection_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("inspections.id", ondelete="CASCADE"), default=None
    )
    # --- #291 the letter to the bank drafted from a realisation request (ADR 0375)
    realisation_request_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("realisation_requests.id", ondelete="CASCADE"), default=None
    )
    doc_number: Mapped[str] = mapped_column(String(100))
    doc_date: Mapped[date]
    status: Mapped[str] = mapped_column(String(16), default=GeneratedStatus.PROPOSED)
    # Which template rendered it: a tenant template (id + its version) or a built-in.
    template_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("document_templates.id", ondelete="SET NULL"), default=None
    )
    template_ref: Mapped[str] = mapped_column(String(120))
    variant: Mapped[str] = mapped_column(String(40))
    locale: Mapped[str] = mapped_column(String(8))
    # The typed data context built from master data, and its hash (reproducibility).
    context: Mapped[dict[str, Any]] = mapped_column(JSONB)
    context_sha256: Mapped[str] = mapped_column(String(64))
    # The rendered HTML (the source of the PDF) and the shared fields read back from it.
    html: Mapped[str] = mapped_column(Text)
    fields: Mapped[dict[str, Any]] = mapped_column(JSONB, default=dict)
    # Document check (ADR 0033): the run on the shipment's field matrix, or findings of the pure
    # engine for a sales-order document (no shipment, so no stored discrepancies).
    check_run_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("check_runs.id", ondelete="SET NULL"), default=None
    )
    blocking_count: Mapped[int] = mapped_column(default=0)
    findings: Mapped[list[dict[str, Any]]] = mapped_column(JSONB, default=list)
    approval_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("approvals.id", ondelete="SET NULL"), default=None, index=True
    )
    # Optional AI assist (off by default): what it chose and why, with the run that produced it.
    ai_run_id: Mapped[uuid.UUID | None] = mapped_column(default=None)
    ai_explanation: Mapped[str | None] = mapped_column(Text, default=None)
    issued_at: Mapped[datetime | None] = mapped_column(default=None)
    # Editing the data behind the document (ADR 0095): `context` is what was rendered; when a
    # person changed values, `base_context` keeps what master data said and `overrides` maps each
    # changed path to its value. `version` is the ETag of `PUT /documents/{id}/data`.
    base_context: Mapped[dict[str, Any] | None] = mapped_column(JSONB, default=None)
    overrides: Mapped[dict[str, Any]] = mapped_column(
        JSONB, default=dict, server_default=text("'{}'::jsonb")
    )
    version: Mapped[int] = mapped_column(default=1, server_default=text("1"))
    # --- #649 out-of-date documents (ADR 0711): issued, current documents whose source data has
    # changed since; `changed_fields` are the data paths that differ from master data today.
    out_of_date: Mapped[bool] = mapped_column(default=False, server_default=text("false"))
    changed_fields: Mapped[list[str]] = mapped_column(
        ARRAY(String(200)), default=list, server_default=text("'{}'")
    )
    staleness_checked_at: Mapped[datetime | None] = mapped_column(default=None)
    # --- end #649


class DocumentDataOverride(UUIDPrimaryKeyMixin, TenantMixin, TimestampMixin, AuditMixin, Base):
    """One change to the data behind a generated document: who, when, the path, old -> new
    (DOC-04's logged overrides). Append-only."""

    __tablename__ = "document_data_overrides"
    __table_args__ = (
        CheckConstraint("path ~ '^[a-z_][a-z0-9_]*(\\.[a-z0-9_]+)*$'", name="path_format"),
        Index("ix_document_data_overrides_document", "tenant_id", "document_id", "created_at"),
    )

    document_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("documents.id", ondelete="CASCADE"))
    generated_document_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("generated_documents.id", ondelete="CASCADE"), index=True
    )
    path: Mapped[str] = mapped_column(String(200))
    # JSON values; None = the master-data value (a revert, or a value added where none was).
    old_value: Mapped[Any] = mapped_column(JSONB(none_as_null=True), nullable=True, default=None)
    new_value: Mapped[Any] = mapped_column(JSONB(none_as_null=True), nullable=True, default=None)
    reason: Mapped[str | None] = mapped_column(Text, default=None)

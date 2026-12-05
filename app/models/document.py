"""Documents: the global type catalogue and canonical field registry, and per-tenant documents,
rendered pages, extracted fields, their evidence and reviewers' corrections (BUILD_PROMPT §4,
schema_v0 sections 9-10, ADRs 0029-0031).

`document_types` and `canonical_fields` are global (no tenant, app role read-only). Everything else
is tenant data under forced RLS. Shipment and order ids are plain UUIDs until those modules merge.
"""

from __future__ import annotations

import uuid
from datetime import date, datetime
from decimal import Decimal
from typing import Any

from sqlalchemy import (
    BigInteger,
    Boolean,
    CheckConstraint,
    Double,
    ForeignKey,
    Index,
    Integer,
    Numeric,
    String,
    Text,
    UniqueConstraint,
    text,
)
from sqlalchemy.dialects.postgresql import ARRAY, JSONB
from sqlalchemy.orm import Mapped, mapped_column

from app.core.constants import PartyRole, TradeDirection
from app.core.document_constants import (
    DocumentCategory,
    DocumentSource,
    DocumentStatus,
    EvidenceSource,
    FieldDataType,
    FieldFeedbackKind,
    FieldGroup,
    FieldNormalizer,
    FieldStatus,
    RenderStatus,
)
from app.db.base import (
    AuditMixin,
    Base,
    TenantMixin,
    TimestampMixin,
    UUIDPrimaryKeyMixin,
    VersionMixin,
    enum_array_check,
    enum_check,
)

# ---------------------------------------------------------------- global registry


class DocumentType(Base):
    """Kinds of trade document. `pack_code` is `_global` for the core set; country packs add
    their own (ADR 0003)."""

    __tablename__ = "document_types"
    __table_args__ = (
        enum_check("category", DocumentCategory),
        enum_check("default_issuer_role", PartyRole, nullable=True),
        enum_array_check("directions", TradeDirection),
        CheckConstraint("code ~ '^[A-Z][A-Z0-9_]{0,31}$'", name="code_format"),
    )

    code: Mapped[str] = mapped_column(String(32), primary_key=True)
    name: Mapped[str] = mapped_column(String(120))
    category: Mapped[str] = mapped_column(String(16))
    default_issuer_role: Mapped[str | None] = mapped_column(String(32))
    we_generate: Mapped[bool] = mapped_column(Boolean, server_default=text("false"))
    # Which trade directions the document usually appears in.
    directions: Mapped[list[str]] = mapped_column(ARRAY(String(8)))
    # Canonical field keys extraction looks for on this type.
    expected_fields: Mapped[list[str]] = mapped_column(
        ARRAY(String(80)), server_default=text("'{}'")
    )
    pack_code: Mapped[str] = mapped_column(String(16), server_default=text("'_global'"))
    description: Mapped[str | None] = mapped_column(Text)
    sort_order: Mapped[int] = mapped_column(Integer, server_default=text("0"))
    is_active: Mapped[bool] = mapped_column(Boolean, server_default=text("true"))


class CanonicalField(Base):
    """One key per business fact across every document type, so checks are deterministic."""

    __tablename__ = "canonical_fields"
    __table_args__ = (
        enum_check("data_type", FieldDataType),
        enum_check("normalizer", FieldNormalizer, nullable=True),
        enum_check("field_group", FieldGroup),
        CheckConstraint("key ~ '^[a-z][a-z0-9_]*(\\.[a-z0-9_]+)*$'", name="key_format"),
    )

    key: Mapped[str] = mapped_column(String(80), primary_key=True)
    label: Mapped[str] = mapped_column(String(120))
    data_type: Mapped[str] = mapped_column(String(16))
    normalizer: Mapped[str | None] = mapped_column(String(32))
    # Where the truth lives in master data, for cross-checks (schema_v0 `master_source`).
    master_source: Mapped[str | None] = mapped_column(String(200))
    field_group: Mapped[str] = mapped_column(String(32))
    # Repeats once per table row (goods lines, containers); `document_fields.row_index` is set.
    is_row_field: Mapped[bool] = mapped_column(Boolean, server_default=text("false"))
    # Below threshold these get a second opinion from another model family (§8.2 step 5).
    is_high_stakes: Mapped[bool] = mapped_column(Boolean, server_default=text("false"))
    # Bank details and similar: values are masked in audit entries.
    is_sensitive: Mapped[bool] = mapped_column(Boolean, server_default=text("false"))
    sort_order: Mapped[int] = mapped_column(Integer, server_default=text("0"))


# ---------------------------------------------------------------- tenant data


class Document(UUIDPrimaryKeyMixin, TenantMixin, TimestampMixin, AuditMixin, Base):
    """One version of one document. Versions of the same document share `lineage_id`; exactly one
    of them is current. The file is content-addressed (`sha256`), so the same bytes are stored
    once per tenant however many documents point at them."""

    __tablename__ = "documents"
    __table_args__ = (
        enum_check("source", DocumentSource),
        enum_check("status", DocumentStatus),
        enum_check("render_status", RenderStatus),
        CheckConstraint("version >= 1", name="version_positive"),
        CheckConstraint("sha256 ~ '^[0-9a-f]{64}$'", name="sha256_format"),
        CheckConstraint("size_bytes > 0", name="size_positive"),
        CheckConstraint("page_count IS NULL OR page_count >= 1", name="page_count_positive"),
        UniqueConstraint("lineage_id", "version"),
        Index(
            "uq_documents_current_per_lineage",
            "lineage_id",
            unique=True,
            postgresql_where=text("is_current"),
        ),
        Index(
            "ix_documents_shipment",
            "tenant_id",
            "shipment_id",
            "document_type_code",
            postgresql_where=text("is_current"),
        ),
        Index("ix_documents_sales_order", "tenant_id", "sales_order_id"),
        Index("ix_documents_purchase_order", "tenant_id", "purchase_order_id"),
        Index("ix_documents_quotation", "tenant_id", "quotation_id"),
        Index("ix_documents_sha256", "tenant_id", "sha256"),
        # Lookups and FK checks by received_via_message_id (M12 load test, migration 0031).
        Index(
            "ix_documents_received_via_message_id",
            "received_via_message_id",
            postgresql_where=text("received_via_message_id IS NOT NULL"),
        ),
        # Lookups and FK checks by issuer (migration 0053).
        Index(
            "ix_documents_issuer_party_id",
            "issuer_party_id",
            postgresql_where=text("issuer_party_id IS NOT NULL"),
        ),
        CheckConstraint("row_version >= 1", name="row_version_positive"),
    )

    lineage_id: Mapped[uuid.UUID]
    version: Mapped[int] = mapped_column(Integer, default=1)
    is_current: Mapped[bool] = mapped_column(Boolean, default=True)
    supersedes_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("documents.id", ondelete="SET NULL"), default=None
    )
    document_type_code: Mapped[str] = mapped_column(
        String(32), ForeignKey("document_types.code"), index=True
    )
    source: Mapped[str] = mapped_column(String(16))
    status: Mapped[str] = mapped_column(String(16))
    # Subjects (ADR 0040: RESTRICT, a document is never cascaded away with its subject).
    shipment_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("shipments.id", ondelete="RESTRICT"), default=None
    )
    sales_order_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("sales_orders.id", ondelete="RESTRICT"), default=None
    )
    purchase_order_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("purchase_orders.id", ondelete="RESTRICT"), default=None
    )
    # A generated quotation (ADR 0089).
    quotation_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("quotations.id", ondelete="RESTRICT"), default=None
    )
    doc_number: Mapped[str | None] = mapped_column(String(100), default=None)
    issued_on: Mapped[date | None] = mapped_column(default=None)
    received_at: Mapped[datetime | None] = mapped_column(default=None)
    # Messages are partitioned; their one-row-per-message key table carries the reference.
    received_via_message_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("message_keys.message_id", ondelete="SET NULL"), default=None
    )
    # The file
    storage_key: Mapped[str] = mapped_column(String(300))
    sha256: Mapped[str] = mapped_column(String(64))
    mime_type: Mapped[str] = mapped_column(String(100))
    size_bytes: Mapped[int] = mapped_column(BigInteger)
    original_filename: Mapped[str] = mapped_column(String(255))
    # Rendering (pages + text layer), done once per file by a worker
    page_count: Mapped[int | None] = mapped_column(Integer, default=None)
    has_text_layer: Mapped[bool | None] = mapped_column(Boolean, default=None)
    render_status: Mapped[str] = mapped_column(String(16), default=RenderStatus.PENDING)
    render_error: Mapped[str | None] = mapped_column(String(500), default=None)
    rendered_at: Mapped[datetime | None] = mapped_column(default=None)
    # Set when the workspace is deleted and this is a statutory record (ADR 0068): the document is
    # kept, unlinked, until this date, then removed.
    retain_until: Mapped[date | None] = mapped_column(default=None)
    # Documents as records (ADR 0094): who issued it (a party, or a name such as a chamber of
    # commerce), its metadata ETag, archive and finalisation.
    issuer_party_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("parties.id", ondelete="SET NULL"), default=None
    )
    issuer_name: Mapped[str | None] = mapped_column(String(300), default=None)
    # `version` numbers the lineage; `row_version` is this row's ETag for metadata edits.
    row_version: Mapped[int] = mapped_column(Integer, default=1, server_default=text("1"))
    # The whole lineage is archived together; the current version then stops being current.
    archived_at: Mapped[datetime | None] = mapped_column(default=None)
    # Finalised (ADR 0095): read-only from then on; a revision makes the next version.
    locked_at: Mapped[datetime | None] = mapped_column(default=None)
    locked_by: Mapped[uuid.UUID | None] = mapped_column(default=None)
    # Why this version was made (`POST /documents/{id}/revise`).
    revision_reason: Mapped[str | None] = mapped_column(Text, default=None)
    # --- #73 retention per record type (ADR 0282): set with `retain_until` when a deletion is
    # requested: the pack rule that decided it (or "default"), and whether its start was assumed.
    retention_basis: Mapped[str | None] = mapped_column(String(120), default=None)
    retention_start_assumed: Mapped[bool] = mapped_column(
        Boolean, default=False, server_default=text("false")
    )
    # --- end #73


    # --- #331 signing (ADR 0362): this version's file carries a digital signature made when it
    # was finalised; the unsigned finalised file stays as the version before it.
    signed: Mapped[bool] = mapped_column(Boolean, default=False, server_default=text("false"))
    # --- end #331


class DocumentPage(UUIDPrimaryKeyMixin, TenantMixin, TimestampMixin, Base):
    """A rendered page: the PNG in storage and, when the PDF has a text layer, its word boxes
    (normalised 0..1, top-left origin) for evidence matching."""

    __tablename__ = "document_pages"
    __table_args__ = (
        UniqueConstraint("document_id", "page_number"),
        CheckConstraint("page_number >= 1", name="page_number_positive"),
        CheckConstraint("width_px > 0 AND height_px > 0", name="size_positive"),
    )

    document_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("documents.id", ondelete="CASCADE"), index=True
    )
    page_number: Mapped[int] = mapped_column(Integer)
    image_key: Mapped[str] = mapped_column(String(300))
    width_px: Mapped[int] = mapped_column(Integer)
    height_px: Mapped[int] = mapped_column(Integer)
    has_text_layer: Mapped[bool] = mapped_column(Boolean, default=False)
    # [{"t": text, "x0", "y0", "x1", "y1", "l": line}, ...] in reading order
    words: Mapped[list[dict[str, Any]]] = mapped_column(JSONB, default=list)


class DocumentField(
    UUIDPrimaryKeyMixin, TenantMixin, TimestampMixin, AuditMixin, VersionMixin, Base
):
    """One canonical field's value on one document (one row per table row for row fields).

    Hard rule 5: an AI value carries its confidence, model, prompt version and evidence.
    `version` is for optimistic concurrency between reviewers (`If-Match`)."""

    __tablename__ = "document_fields"
    __table_args__ = (
        enum_check("status", FieldStatus),
        UniqueConstraint(
            "document_id", "field_key", "row_index", postgresql_nulls_not_distinct=True
        ),
        CheckConstraint("row_index IS NULL OR row_index >= 0", name="row_index_positive"),
        CheckConstraint(
            "confidence IS NULL OR (confidence >= 0 AND confidence <= 1)", name="confidence_range"
        ),
        CheckConstraint(
            "status <> 'auto_accepted' OR (confidence IS NOT NULL AND model IS NOT NULL"
            " AND prompt_version IS NOT NULL)",
            name="auto_accept_has_provenance",
        ),
        Index("ix_document_fields_key", "tenant_id", "field_key"),
    )

    document_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("documents.id", ondelete="CASCADE"), index=True
    )
    field_key: Mapped[str] = mapped_column(String(80), ForeignKey("canonical_fields.key"))
    row_index: Mapped[int | None] = mapped_column(Integer, default=None)
    value_text: Mapped[str | None] = mapped_column(Text, default=None)
    normalized: Mapped[Any] = mapped_column(JSONB(none_as_null=True), nullable=True, default=None)
    status: Mapped[str] = mapped_column(String(16))
    confidence: Mapped[Decimal | None] = mapped_column(Numeric(5, 4), default=None)
    model: Mapped[str | None] = mapped_column(String(100), default=None)
    prompt_version: Mapped[str | None] = mapped_column(String(64), default=None)
    ai_run_id: Mapped[uuid.UUID | None] = mapped_column(default=None)
    reviewed_by: Mapped[uuid.UUID | None] = mapped_column(default=None)
    reviewed_at: Mapped[datetime | None] = mapped_column(default=None)


class FieldEvidence(UUIDPrimaryKeyMixin, TenantMixin, TimestampMixin, Base):
    """Where a value was read: page, quoted span and, only when the quote was found among the
    page's words, its box (`app.core.evidence`). AI never supplies the box itself."""

    __tablename__ = "field_evidence"
    __table_args__ = (
        enum_check("source", EvidenceSource),
        CheckConstraint("page_number >= 1", name="page_number_positive"),
        CheckConstraint(
            "(x0 IS NULL AND y0 IS NULL AND x1 IS NULL AND y1 IS NULL) OR "
            "(x0 IS NOT NULL AND y0 IS NOT NULL AND x1 IS NOT NULL AND y1 IS NOT NULL "
            "AND 0 <= x0 AND x0 <= x1 AND x1 <= 1 AND 0 <= y0 AND y0 <= y1 AND y1 <= 1)",
            name="bbox_valid",
        ),
    )

    document_field_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("document_fields.id", ondelete="CASCADE"), index=True
    )
    page_number: Mapped[int] = mapped_column(Integer)
    x0: Mapped[float | None] = mapped_column(Double, default=None)
    y0: Mapped[float | None] = mapped_column(Double, default=None)
    x1: Mapped[float | None] = mapped_column(Double, default=None)
    y1: Mapped[float | None] = mapped_column(Double, default=None)
    # One box per text line the quote spans: [{"x0", "y0", "x1", "y1"}, ...]
    boxes: Mapped[list[dict[str, Any]]] = mapped_column(JSONB, default=list)
    quote: Mapped[str] = mapped_column(Text)
    source: Mapped[str] = mapped_column(String(16))
    reader_model: Mapped[str | None] = mapped_column(String(100), default=None)


class FieldCorrection(UUIDPrimaryKeyMixin, TenantMixin, TimestampMixin, Base):
    """A reviewer's confirmation or correction of a field (BUILD_PROMPT §9.4). Keeps what the AI
    said and its provenance, so corrections can feed recalibration and golden sets. The approvals
    module's general `feedback` table will take these over (ADR 0031)."""

    __tablename__ = "field_corrections"
    __table_args__ = (
        enum_check("kind", FieldFeedbackKind),
        enum_check("previous_status", FieldStatus, nullable=True),
        Index("ix_field_corrections_document", "tenant_id", "document_id"),
        Index("ix_field_corrections_key", "tenant_id", "field_key"),
    )

    document_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("documents.id", ondelete="CASCADE"))
    document_field_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("document_fields.id", ondelete="CASCADE"), index=True
    )
    field_key: Mapped[str] = mapped_column(String(80))
    row_index: Mapped[int | None] = mapped_column(Integer, default=None)
    kind: Mapped[str] = mapped_column(String(16))
    # None when the reviewer added a value the AI hadn't found.
    previous_status: Mapped[str | None] = mapped_column(String(16), default=None)
    previous_value: Mapped[str | None] = mapped_column(Text, default=None)
    previous_normalized: Mapped[Any] = mapped_column(
        JSONB(none_as_null=True), nullable=True, default=None
    )
    new_value: Mapped[str | None] = mapped_column(Text, default=None)
    new_normalized: Mapped[Any] = mapped_column(
        JSONB(none_as_null=True), nullable=True, default=None
    )
    reason: Mapped[str | None] = mapped_column(Text, default=None)
    # Provenance of the value being judged
    confidence: Mapped[Decimal | None] = mapped_column(Numeric(5, 4), default=None)
    model: Mapped[str | None] = mapped_column(String(100), default=None)
    prompt_version: Mapped[str | None] = mapped_column(String(64), default=None)
    ai_run_id: Mapped[uuid.UUID | None] = mapped_column(default=None)
    actor_id: Mapped[uuid.UUID | None] = mapped_column(default=None)

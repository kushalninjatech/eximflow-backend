"""A buyer's purchase order captured against a sales order and compared with the accepted
quotation (ADR 0136). Each capture is a revision (the buyer may send a revised PO); its values
were typed by a person or read from the PO document by a reader with evidence on every value
(hard rule 5). Differences are computed deterministically and each needs a person's decision
before the order is confirmed. Tenant-scoped with forced RLS (migration 0072)."""

from __future__ import annotations

import uuid
from datetime import date, datetime
from decimal import Decimal
from typing import Any

from sqlalchemy import (
    CheckConstraint,
    Date,
    ForeignKey,
    Index,
    Numeric,
    String,
    Text,
    UniqueConstraint,
    text,
)
from sqlalchemy.dialects.postgresql import ARRAY, JSONB
from sqlalchemy.orm import Mapped, mapped_column

from app.core.order_constants import IncotermCode, PaymentMethod
from app.core.sell_constants import (
    BaselineKind,
    BuyerPoStatus,
    CaptureMethod,
    DifferenceCode,
    DifferenceDecision,
    DifferenceSeverity,
    DifferenceStatus,
)
from app.db.base import (
    AuditMixin,
    Base,
    TenantMixin,
    TimestampMixin,
    UUIDPrimaryKeyMixin,
    VersionMixin,
    enum_check,
)
from app.db.entities import EntityScopedMixin


class BuyerPurchaseOrder(
    EntityScopedMixin,
    UUIDPrimaryKeyMixin,
    TenantMixin,
    TimestampMixin,
    AuditMixin,
    VersionMixin,
    Base,
):
    __tablename__ = "buyer_purchase_orders"
    __table_args__ = (
        UniqueConstraint("sales_order_id", "revision_no", name="uq_buyer_purchase_orders_revision"),
        Index(
            "uq_buyer_purchase_orders_current",
            "sales_order_id",
            unique=True,
            postgresql_where=text("status = 'current'"),
        ),
        enum_check("status", BuyerPoStatus),
        enum_check("capture_method", CaptureMethod),
        enum_check("baseline_kind", BaselineKind),
        enum_check("incoterm", IncotermCode, nullable=True),
        enum_check("payment_method", PaymentMethod, nullable=True),
        CheckConstraint("revision_no >= 1", name="revision_positive"),
        CheckConstraint("currency IS NULL OR currency ~ '^[A-Z]{3}$'", name="currency_format"),
        CheckConstraint("total_amount IS NULL OR total_amount >= 0", name="total_non_negative"),
        # Hard rule 5: values read by AI carry the model, prompt version and confidence.
        CheckConstraint(
            "capture_method = 'manual' OR (model IS NOT NULL AND prompt_version IS NOT NULL "
            "AND confidence IS NOT NULL)",
            name="ai_provenance",
        ),
        CheckConstraint(
            "capture_method = 'ai' OR reviewed_at IS NOT NULL", name="typed_is_reviewed"
        ),
        CheckConstraint(
            "confidence IS NULL OR (confidence >= 0 AND confidence <= 1)", name="confidence_range"
        ),
    )

    sales_order_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("sales_orders.id", ondelete="CASCADE"), index=True
    )
    revision_no: Mapped[int]
    status: Mapped[str] = mapped_column(String(16), default=BuyerPoStatus.CURRENT)
    capture_method: Mapped[str] = mapped_column(String(8))
    baseline_kind: Mapped[str] = mapped_column(String(16))
    quotation_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("quotations.id", ondelete="SET NULL"), default=None
    )
    # The PO file (uploaded, or saved from an inbox attachment) on the sales order.
    document_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("documents.id", ondelete="SET NULL"), default=None, index=True
    )
    po_number: Mapped[str | None] = mapped_column(String(100), default=None)
    po_date: Mapped[date | None] = mapped_column(Date, default=None)
    currency: Mapped[str | None] = mapped_column(String(3), default=None)
    incoterm: Mapped[str | None] = mapped_column(String(3), default=None)
    incoterm_place: Mapped[str | None] = mapped_column(String(200), default=None)
    payment_terms: Mapped[str | None] = mapped_column(String(500), default=None)
    payment_method: Mapped[str | None] = mapped_column(String(16), default=None)
    latest_ship_date: Mapped[date | None] = mapped_column(Date, default=None)
    partial_shipment_allowed: Mapped[bool | None] = mapped_column(default=None)
    transhipment_allowed: Mapped[bool | None] = mapped_column(default=None)
    documents_required: Mapped[list[str]] = mapped_column(
        ARRAY(String(200)), default=list, server_default=text("'{}'")
    )
    marking: Mapped[str | None] = mapped_column(Text, default=None)
    notes: Mapped[str | None] = mapped_column(Text, default=None)
    total_amount: Mapped[Decimal | None] = mapped_column(default=None)
    # {field: {quote, page, found, bbox, confidence}} for values read by AI (hard rule 5).
    evidence: Mapped[dict[str, Any]] = mapped_column(JSONB, default=dict, server_default="{}")
    ai_run_id: Mapped[uuid.UUID | None] = mapped_column(default=None)
    model: Mapped[str | None] = mapped_column(String(80), default=None)
    prompt_version: Mapped[str | None] = mapped_column(String(40), default=None)
    confidence: Mapped[Decimal | None] = mapped_column(Numeric(5, 4), default=None)
    # Issues found while reading (evidence not on the page, values that failed validation...).
    read_issues: Mapped[list[str]] = mapped_column(
        ARRAY(String(80)), default=list, server_default=text("'{}'")
    )
    # A person looked at the captured values (typed captures are reviewed when typed).
    reviewed_at: Mapped[datetime | None] = mapped_column(default=None)
    reviewed_by: Mapped[uuid.UUID | None] = mapped_column(default=None)
    compared_at: Mapped[datetime | None] = mapped_column(default=None)


class BuyerPoLine(UUIDPrimaryKeyMixin, TenantMixin, TimestampMixin, Base):
    __tablename__ = "buyer_po_lines"
    __table_args__ = (
        UniqueConstraint("buyer_po_id", "line_no", name="uq_buyer_po_lines_line_no"),
        CheckConstraint("line_no >= 1", name="line_no_positive"),
        CheckConstraint("quantity > 0", name="quantity_positive"),
        CheckConstraint("unit_price IS NULL OR unit_price >= 0", name="unit_price_non_negative"),
        CheckConstraint("amount IS NULL OR amount >= 0", name="amount_non_negative"),
        CheckConstraint(
            "quotation_line_no IS NULL OR quotation_line_no >= 1", name="quotation_line_positive"
        ),
    )

    buyer_po_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("buyer_purchase_orders.id", ondelete="CASCADE"), index=True
    )
    line_no: Mapped[int]
    description: Mapped[str] = mapped_column(String(1000))
    # The buyer's own item code.
    item_code: Mapped[str | None] = mapped_column(String(100), default=None)
    product_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("products.id", ondelete="RESTRICT"), default=None, index=True
    )
    # A person's mapping to the quoted line it answers (overrides automatic matching).
    quotation_line_no: Mapped[int | None] = mapped_column(default=None)
    quantity: Mapped[Decimal]
    unit: Mapped[str] = mapped_column(String(8))
    unit_price: Mapped[Decimal | None] = mapped_column(default=None)
    amount: Mapped[Decimal | None] = mapped_column(default=None)
    delivery_date: Mapped[date | None] = mapped_column(Date, default=None)
    evidence: Mapped[dict[str, Any]] = mapped_column(JSONB, default=dict, server_default="{}")


class BuyerPoDifference(UUIDPrimaryKeyMixin, TenantMixin, TimestampMixin, Base):
    __tablename__ = "buyer_po_differences"
    __table_args__ = (
        UniqueConstraint("buyer_po_id", "fingerprint", name="uq_buyer_po_differences_fingerprint"),
        enum_check("code", DifferenceCode),
        enum_check("severity", DifferenceSeverity),
        enum_check("status", DifferenceStatus),
        enum_check("decision", DifferenceDecision),
        CheckConstraint("(decision = 'pending') = (decided_at IS NULL)", name="decision_has_time"),
        CheckConstraint("fingerprint ~ '^[0-9a-f]{64}$'", name="fingerprint_format"),
        Index("ix_buyer_po_differences_order", "tenant_id", "sales_order_id"),
    )

    buyer_po_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("buyer_purchase_orders.id", ondelete="CASCADE"), index=True
    )
    sales_order_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("sales_orders.id", ondelete="CASCADE")
    )
    position: Mapped[int]
    fingerprint: Mapped[str] = mapped_column(String(64))
    code: Mapped[str] = mapped_column(String(32))
    field: Mapped[str] = mapped_column(String(80))
    line_no: Mapped[int | None] = mapped_column(default=None)
    quoted: Mapped[str | None] = mapped_column(Text, default=None)
    ordered: Mapped[str | None] = mapped_column(Text, default=None)
    severity: Mapped[str] = mapped_column(String(8))
    message: Mapped[str] = mapped_column(String(500))
    status: Mapped[str] = mapped_column(String(8), default=DifferenceStatus.OPEN)
    decision: Mapped[str] = mapped_column(String(8), default=DifferenceDecision.PENDING)
    decision_note: Mapped[str | None] = mapped_column(String(500), default=None)
    decided_by: Mapped[uuid.UUID | None] = mapped_column(default=None)
    decided_at: Mapped[datetime | None] = mapped_column(default=None)

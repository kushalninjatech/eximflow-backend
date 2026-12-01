"""Sales work around the commercial documents (C1, ADRs 0086-0088): a quotation's cost sheet, the
buyer's responses to it, a sales order's amendment history and its line cancellations.

All tenant-scoped with forced RLS (migration 0051). Money is NUMERIC(18,4) in the document's
currency; quantities carry the line's unit.
"""

from __future__ import annotations

import uuid
from datetime import datetime
from decimal import Decimal
from typing import Any

from sqlalchemy import CheckConstraint, ForeignKey, Index, String, Text, UniqueConstraint
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from app.core.order_constants import IncotermCode
from app.core.sales_constants import (
    CancellationKind,
    ResponseChannel,
    ResponseDecision,
    ResponseOutcome,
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


class QuotationCostSheet(
    UUIDPrimaryKeyMixin, TenantMixin, TimestampMixin, AuditMixin, VersionMixin, Base
):
    """The worksheet behind a quotation's prices (QUO-03, ADR 0086): what each line costs, the
    cost elements by basis, the rates, incentives and margin, and the ladder they give. Replaced
    whole by `PUT`; the inputs are kept as typed JSON (validated by the API schema on every
    write) and the computed ladder as a snapshot of what was shown."""

    __tablename__ = "quotation_cost_sheets"
    __table_args__ = (
        UniqueConstraint("quotation_id", name="uq_quotation_cost_sheets_quotation_id"),
        CheckConstraint("currency ~ '^[A-Z]{3}$'", name="currency_format"),
        CheckConstraint(
            "margin_pct IS NULL OR (margin_pct > -100 AND margin_pct < 100)",
            name="margin_pct_range",
        ),
        enum_check("target_incoterm", IncotermCode, nullable=True),
    )

    quotation_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("quotations.id", ondelete="CASCADE"))
    # The quotation's currency when the sheet was saved (the ladder's currency).
    currency: Mapped[str] = mapped_column(String(3))
    margin_pct: Mapped[Decimal | None] = mapped_column(default=None)
    target_incoterm: Mapped[str | None] = mapped_column(String(3), default=None)
    lines: Mapped[list[dict[str, Any]]] = mapped_column(JSONB, default=list)
    elements: Mapped[list[dict[str, Any]]] = mapped_column(JSONB, default=list)
    fx_rates: Mapped[list[dict[str, Any]]] = mapped_column(JSONB, default=list)
    incentives: Mapped[list[dict[str, Any]]] = mapped_column(JSONB, default=list)
    result: Mapped[dict[str, Any]] = mapped_column(JSONB, default=dict)
    computed_at: Mapped[datetime]
    # When its prices were last written onto the quotation ("apply").
    applied_at: Mapped[datetime | None] = mapped_column(default=None)


class QuotationResponse(UUIDPrimaryKeyMixin, TenantMixin, TimestampMixin, AuditMixin, Base):
    """What the buyer said about a sent quotation (QUO-08): per line accepted, rejected or a
    counter-offer. A fact; it changes no status by itself."""

    __tablename__ = "quotation_responses"
    __table_args__ = (
        enum_check("outcome", ResponseOutcome),
        enum_check("channel", ResponseChannel, nullable=True),
        Index("ix_quotation_responses_quotation", "tenant_id", "quotation_id", "received_at"),
    )

    quotation_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("quotations.id", ondelete="CASCADE"))
    outcome: Mapped[str] = mapped_column(String(16))
    channel: Mapped[str | None] = mapped_column(String(16), default=None)
    received_at: Mapped[datetime]
    note: Mapped[str | None] = mapped_column(Text, default=None)


class QuotationResponseLine(UUIDPrimaryKeyMixin, TenantMixin, TimestampMixin, Base):
    __tablename__ = "quotation_response_lines"
    __table_args__ = (
        UniqueConstraint("response_id", "line_no", name="uq_quotation_response_lines_line_no"),
        enum_check("decision", ResponseDecision),
        CheckConstraint("line_no >= 1", name="line_no_positive"),
        CheckConstraint(
            "counter_unit_price IS NULL OR counter_unit_price >= 0", name="counter_price_range"
        ),
        CheckConstraint(
            "counter_quantity IS NULL OR counter_quantity > 0", name="counter_quantity_positive"
        ),
        CheckConstraint(
            "decision = 'counter' OR (counter_unit_price IS NULL AND counter_quantity IS NULL)",
            name="counter_values_only_on_counter",
        ),
    )

    response_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("quotation_responses.id", ondelete="CASCADE"), index=True
    )
    quotation_line_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("quotation_lines.id", ondelete="SET NULL"), default=None
    )
    line_no: Mapped[int]
    decision: Mapped[str] = mapped_column(String(16))
    counter_unit_price: Mapped[Decimal | None] = mapped_column(default=None)
    counter_quantity: Mapped[Decimal | None] = mapped_column(default=None)
    note: Mapped[str | None] = mapped_column(String(500), default=None)


class SalesOrderVersion(UUIDPrimaryKeyMixin, TenantMixin, TimestampMixin, AuditMixin, Base):
    """One version of a sales order (SO-02g, ADR 0088): the order as it stood after an amendment,
    with the reason and the field-level changes. Version 0 is the order before its first
    amendment (written with that amendment)."""

    __tablename__ = "sales_order_versions"
    __table_args__ = (
        UniqueConstraint("sales_order_id", "version_no", name="uq_sales_order_versions_version_no"),
        CheckConstraint("version_no >= 0", name="version_no_non_negative"),
        CheckConstraint("(version_no = 0) = (reason IS NULL)", name="reason_after_first"),
    )

    sales_order_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("sales_orders.id", ondelete="CASCADE")
    )
    version_no: Mapped[int]
    reason: Mapped[str | None] = mapped_column(String(500), default=None)
    changes: Mapped[dict[str, Any]] = mapped_column(JSONB, default=dict)
    snapshot: Mapped[dict[str, Any]] = mapped_column(JSONB, default=dict)


class SalesOrderLineCancellation(
    UUIDPrimaryKeyMixin, TenantMixin, TimestampMixin, AuditMixin, Base
):
    """Part of a sales-order line that won't be shipped (SO-05): cancelled, or short-closed."""

    __tablename__ = "sales_order_line_cancellations"
    __table_args__ = (
        enum_check("kind", CancellationKind),
        CheckConstraint("quantity > 0", name="quantity_positive"),
    )

    sales_order_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("sales_orders.id", ondelete="CASCADE"), index=True
    )
    sales_order_line_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("sales_order_lines.id", ondelete="CASCADE"), index=True
    )
    kind: Mapped[str] = mapped_column(String(16))
    quantity: Mapped[Decimal]
    unit: Mapped[str] = mapped_column(String(8))
    reason: Mapped[str] = mapped_column(String(500))

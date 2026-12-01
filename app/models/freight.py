"""Freight quotes from forwarders and carriers for a lane and equipment, with their charge lines
(schema_v0 `freight_quotes`, generalised: lanes before a shipment exists, typed charge lines).
"""

from __future__ import annotations

import uuid
from datetime import date, datetime
from decimal import Decimal
from typing import Any

from sqlalchemy import CheckConstraint, ForeignKey, Index, Numeric, String, Text
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from app.core.tracking_constants import (
    ChargeBasis,
    ChargeCode,
    ChargeSide,
    FreightQuoteSource,
    FreightQuoteStatus,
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

_LOCODE = "~ '^[A-Z]{2}[A-Z2-9]{3}$'"


class FreightQuote(
    UUIDPrimaryKeyMixin, TenantMixin, TimestampMixin, AuditMixin, VersionMixin, Base
):
    __tablename__ = "freight_quotes"
    __table_args__ = (
        enum_check("status", FreightQuoteStatus),
        enum_check("source", FreightQuoteSource),
        CheckConstraint(f"origin {_LOCODE}", name="origin_format"),
        CheckConstraint(f"destination {_LOCODE}", name="destination_format"),
        CheckConstraint("equipment ~ '^[0-9A-Z]{4}$'", name="equipment_format"),
        CheckConstraint("container_count >= 1", name="container_count_positive"),
        CheckConstraint("transit_days IS NULL OR transit_days >= 0", name="transit_days"),
        CheckConstraint(
            "free_days_origin IS NULL OR free_days_origin >= 0", name="free_days_origin"
        ),
        CheckConstraint(
            "free_days_destination IS NULL OR free_days_destination >= 0",
            name="free_days_destination",
        ),
        CheckConstraint(
            "(per_diem_amount IS NULL) = (per_diem_currency IS NULL)", name="per_diem_currency"
        ),
        CheckConstraint(
            "(landed_amount IS NULL) = (landed_currency IS NULL)", name="landed_currency"
        ),
        CheckConstraint(
            "confidence IS NULL OR (confidence >= 0 AND confidence <= 1)", name="confidence_range"
        ),
        # AI-read quotes carry the model and prompt version that produced them (hard rule 5).
        CheckConstraint(
            "source <> 'ai' OR (model IS NOT NULL AND prompt_version IS NOT NULL)",
            name="ai_provenance",
        ),
        Index("ix_freight_quotes_lane", "tenant_id", "origin", "destination", "equipment"),
        Index("ix_freight_quotes_shipment", "shipment_id"),
        Index("ix_freight_quotes_tenant_created", "tenant_id", "created_at", "id"),
    )

    shipment_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("shipments.id", ondelete="SET NULL"), default=None
    )
    # The forwarder or carrier that quoted (master data).
    provider_party_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("parties.id"))
    origin: Mapped[str] = mapped_column(String(5))
    destination: Mapped[str] = mapped_column(String(5))
    # ISO 6346 size-type: 22G1 (20' GP), 45G1 (40' HC) ...
    equipment: Mapped[str] = mapped_column(String(4))
    container_count: Mapped[int] = mapped_column(default=1)
    status: Mapped[str] = mapped_column(String(20), default=FreightQuoteStatus.RECEIVED)
    source: Mapped[str] = mapped_column(String(8), default=FreightQuoteSource.MANUAL)
    carrier_name: Mapped[str | None] = mapped_column(String(120), default=None)
    valid_until: Mapped[date | None] = mapped_column(default=None)
    transit_days: Mapped[int | None] = mapped_column(default=None)
    free_days_origin: Mapped[int | None] = mapped_column(default=None)
    free_days_destination: Mapped[int | None] = mapped_column(default=None)
    # Daily demurrage/detention per container after the free days (values the free days).
    per_diem_amount: Mapped[Decimal | None] = mapped_column(default=None)
    per_diem_currency: Mapped[str | None] = mapped_column(String(3), default=None)
    # Landed freight cost: stored when every line shares one currency (no FX guesses).
    landed_amount: Mapped[Decimal | None] = mapped_column(default=None)
    landed_currency: Mapped[str | None] = mapped_column(String(3), default=None)
    pricing_issues: Mapped[list[str]] = mapped_column(JSONB, default=list)
    # Where it came from: the inbound message it was read from, with quoted evidence.
    source_message_id: Mapped[uuid.UUID | None] = mapped_column(default=None)
    evidence: Mapped[list[dict[str, Any]]] = mapped_column(JSONB, default=list)
    confidence: Mapped[Decimal | None] = mapped_column(Numeric(5, 4), default=None)
    needs_review: Mapped[bool] = mapped_column(default=False)
    ai_run_id: Mapped[uuid.UUID | None] = mapped_column(default=None)
    model: Mapped[str | None] = mapped_column(String(80), default=None)
    prompt_version: Mapped[str | None] = mapped_column(String(32), default=None)
    # The approvals that asked for this quote and that request the booking.
    request_approval_id: Mapped[uuid.UUID | None] = mapped_column(default=None)
    booking_approval_id: Mapped[uuid.UUID | None] = mapped_column(default=None)
    received_at: Mapped[datetime | None] = mapped_column(default=None)
    notes: Mapped[str | None] = mapped_column(Text, default=None)


class FreightQuoteLine(UUIDPrimaryKeyMixin, TenantMixin, TimestampMixin, Base):
    __tablename__ = "freight_quote_lines"
    __table_args__ = (
        enum_check("charge_code", ChargeCode),
        enum_check("side", ChargeSide),
        enum_check("basis", ChargeBasis),
        CheckConstraint("quantity >= 1", name="quantity_positive"),
        CheckConstraint("unit_amount >= 0", name="unit_amount_not_negative"),
        Index("ix_freight_quote_lines_quote", "quote_id", "line_no", unique=True),
    )

    quote_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("freight_quotes.id", ondelete="CASCADE"))
    line_no: Mapped[int]
    charge_code: Mapped[str] = mapped_column(String(8))
    side: Mapped[str] = mapped_column(String(12))
    basis: Mapped[str] = mapped_column(String(16))
    description: Mapped[str | None] = mapped_column(String(200), default=None)
    unit_amount: Mapped[Decimal]
    # Units charged: containers for per-container charges, 1 otherwise.
    quantity: Mapped[int] = mapped_column(default=1)
    currency: Mapped[str] = mapped_column(String(3))
    # unit_amount x quantity, rounded once to the currency's minor unit.
    amount: Mapped[Decimal]
    # Verbatim quote from the message the charge was read from (AI-read quotes).
    evidence: Mapped[str | None] = mapped_column(String(500), default=None)

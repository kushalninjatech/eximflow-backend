"""Live tracking: provider subscriptions, DCSA-normalised events, vessel positions, and the
exception plans built when tracking shows the plan broke (ADR 0055-0057).

These are not part of the shipment aggregate: what they mean for the shipment (milestones, ETA,
tasks; the status tracks derive from the milestones) is applied only by `ShipmentCoordinator`
through proposals (ADR 0002, 0071).
"""

from __future__ import annotations

import uuid
from datetime import datetime
from decimal import Decimal
from typing import Any

from sqlalchemy import CheckConstraint, ForeignKey, Index, Numeric, String, Text, text
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from app.core.tracking_constants import (
    DcsaEventType,
    EmptyIndicator,
    EventClassifier,
    ExceptionKind,
    ExceptionStatus,
    LocationRole,
    SubscriptionStatus,
    TrackingProviderName,
    TrackingRefType,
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


class TrackingSubscription(UUIDPrimaryKeyMixin, TenantMixin, TimestampMixin, AuditMixin, Base):
    """One tracked number (container, booking or BL) of a shipment at one provider."""

    __tablename__ = "tracking_subscriptions"
    __table_args__ = (
        enum_check("provider", TrackingProviderName),
        enum_check("ref_type", TrackingRefType),
        enum_check("status", SubscriptionStatus),
        CheckConstraint(
            "carrier_scac IS NULL OR carrier_scac ~ '^[A-Z]{2,4}$'", name="carrier_scac_format"
        ),
        Index(
            "uq_tracking_subscriptions_ref",
            "shipment_id",
            "provider",
            "ref_type",
            "ref_value",
            unique=True,
        ),
        Index("ix_tracking_subscriptions_external", "provider", "external_id"),
        Index("ix_tracking_subscriptions_external_ref", "provider", "external_ref"),
        Index("ix_tracking_subscriptions_poll", "status", "next_poll_at"),
    )

    shipment_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("shipments.id", ondelete="CASCADE"), index=True
    )
    container_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("containers.id", ondelete="SET NULL"), default=None
    )
    provider: Mapped[str] = mapped_column(String(16))
    ref_type: Mapped[str] = mapped_column(String(16))
    ref_value: Mapped[str] = mapped_column(String(64))
    carrier_scac: Mapped[str | None] = mapped_column(String(4), default=None)
    # The provider's id for our request, and its own shipment id once it knows it.
    external_id: Mapped[str | None] = mapped_column(String(128), default=None)
    external_ref: Mapped[str | None] = mapped_column(String(128), default=None)
    status: Mapped[str] = mapped_column(String(16), default=SubscriptionStatus.PENDING)
    failure_reason: Mapped[str | None] = mapped_column(String(300), default=None)
    # When the worker should next talk to the provider (register, poll, stop). Pushed out by
    # every webhook, so polling only happens when webhooks go quiet.
    next_poll_at: Mapped[datetime | None] = mapped_column(default=None)
    last_polled_at: Mapped[datetime | None] = mapped_column(default=None)
    last_webhook_at: Mapped[datetime | None] = mapped_column(default=None)
    last_event_at: Mapped[datetime | None] = mapped_column(default=None)
    poll_failures: Mapped[int] = mapped_column(default=0)
    # Last free day per container number (ISO dates) as the provider last reported them.
    last_free_days: Mapped[dict[str, Any]] = mapped_column(JSONB, default=dict)


class TrackingEvent(UUIDPrimaryKeyMixin, TenantMixin, TimestampMixin, Base):
    """A DCSA Track & Trace event as a provider reported it (schema_v0 `tracking_events`)."""

    __tablename__ = "tracking_events"
    __table_args__ = (
        # Lookups and FK checks by container_id (M12 load test, migration 0031).
        Index(
            "ix_tracking_events_container_id",
            "container_id",
            postgresql_where=text("container_id IS NOT NULL"),
        ),
        enum_check("provider", TrackingProviderName),
        enum_check("event_type", DcsaEventType),
        enum_check("classifier", EventClassifier),
        enum_check("location_role", LocationRole),
        enum_check("empty_indicator", EmptyIndicator, nullable=True),
        CheckConstraint("event_code ~ '^[A-Z]{4}$'", name="event_code_format"),
        CheckConstraint(
            "location_unlocode IS NULL OR location_unlocode ~ '^[A-Z]{2}[A-Z2-9]{3}$'",
            name="location_unlocode_format",
        ),
        # Replays (webhook retries, overlapping polls) store nothing twice.
        Index(
            "uq_tracking_events_provider_event",
            "tenant_id",
            "shipment_id",
            "provider",
            "provider_event_id",
            unique=True,
        ),
        Index("ix_tracking_events_shipment_at", "shipment_id", "event_at"),
    )

    shipment_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("shipments.id", ondelete="CASCADE"))
    subscription_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("tracking_subscriptions.id", ondelete="SET NULL"), default=None, index=True
    )
    container_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("containers.id", ondelete="SET NULL"), default=None
    )
    container_number: Mapped[str | None] = mapped_column(String(11), default=None)
    provider: Mapped[str] = mapped_column(String(16))
    provider_event_id: Mapped[str] = mapped_column(String(255))
    event_type: Mapped[str] = mapped_column(String(16))
    event_code: Mapped[str] = mapped_column(String(4))
    classifier: Mapped[str] = mapped_column(String(3))
    event_at: Mapped[datetime]
    location_unlocode: Mapped[str | None] = mapped_column(String(5), default=None)
    location_name: Mapped[str | None] = mapped_column(String(200), default=None)
    location_role: Mapped[str] = mapped_column(String(16), default=LocationRole.UNKNOWN)
    vessel_name: Mapped[str | None] = mapped_column(String(120), default=None)
    vessel_imo: Mapped[str | None] = mapped_column(String(7), default=None)
    voyage_no: Mapped[str | None] = mapped_column(String(32), default=None)
    empty_indicator: Mapped[str | None] = mapped_column(String(5), default=None)
    source_event: Mapped[str | None] = mapped_column(String(120), default=None)
    # The provider's payload for this event, as received (never shown to other tenants).
    raw: Mapped[dict[str, Any]] = mapped_column(JSONB, default=dict)
    received_at: Mapped[datetime]


class VesselPositionRow(UUIDPrimaryKeyMixin, TenantMixin, TimestampMixin, Base):
    """Last known positions of the vessel carrying a shipment (for the map)."""

    __tablename__ = "vessel_positions"
    __table_args__ = (
        enum_check("provider", TrackingProviderName),
        CheckConstraint("latitude BETWEEN -90 AND 90", name="latitude_range"),
        CheckConstraint("longitude BETWEEN -180 AND 180", name="longitude_range"),
        Index(
            "uq_vessel_positions_point",
            "shipment_id",
            "vessel_key",
            "position_at",
            unique=True,
        ),
        Index("ix_vessel_positions_shipment_at", "shipment_id", "position_at"),
    )

    shipment_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("shipments.id", ondelete="CASCADE"))
    provider: Mapped[str] = mapped_column(String(16))
    # IMO when known, else the upper-cased name: the identity used to dedupe positions.
    vessel_key: Mapped[str] = mapped_column(String(120))
    vessel_name: Mapped[str | None] = mapped_column(String(120), default=None)
    vessel_imo: Mapped[str | None] = mapped_column(String(7), default=None)
    latitude: Mapped[Decimal] = mapped_column(Numeric(9, 6))
    longitude: Mapped[Decimal] = mapped_column(Numeric(9, 6))
    speed_knots: Mapped[Decimal | None] = mapped_column(Numeric(6, 2), default=None)
    heading_degrees: Mapped[int | None] = mapped_column(default=None)
    position_at: Mapped[datetime]


class ShipmentException(
    UUIDPrimaryKeyMixin, TenantMixin, TimestampMixin, AuditMixin, VersionMixin, Base
):
    """Something broke the plan (rolled container, missed cut-off ...) and the recovery options
    computed for it. A person picks one; its tasks, timers and drafts are created then."""

    __tablename__ = "shipment_exceptions"
    __table_args__ = (
        enum_check("kind", ExceptionKind),
        enum_check("status", ExceptionStatus),
        CheckConstraint(
            "status <> 'resolved' OR chosen_option IS NOT NULL", name="resolved_has_choice"
        ),
        Index(
            "uq_shipment_exceptions_dedupe",
            "tenant_id",
            "dedupe_key",
            unique=True,
            postgresql_where=text("dedupe_key IS NOT NULL"),
        ),
        Index("ix_shipment_exceptions_shipment", "shipment_id", "created_at"),
    )

    shipment_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("shipments.id", ondelete="CASCADE"))
    kind: Mapped[str] = mapped_column(String(32))
    status: Mapped[str] = mapped_column(String(16), default=ExceptionStatus.OPEN)
    summary: Mapped[str] = mapped_column(String(300))
    # The facts the options were computed from (dates, vessel, delay), for display and audit.
    facts: Mapped[dict[str, Any]] = mapped_column(JSONB, default=dict)
    options: Mapped[list[dict[str, Any]]] = mapped_column(JSONB, default=list)
    # Who wrote the option wording: a model (run id) or the deterministic templates.
    wording_ai_run_id: Mapped[uuid.UUID | None] = mapped_column(default=None)
    chosen_option: Mapped[str | None] = mapped_column(String(32), default=None)
    chosen_by: Mapped[uuid.UUID | None] = mapped_column(default=None)
    chosen_at: Mapped[datetime | None] = mapped_column(default=None)
    # Approvals, tasks and timers created when the option was chosen.
    outcome: Mapped[dict[str, Any]] = mapped_column(JSONB, default=dict)
    note: Mapped[str | None] = mapped_column(Text, default=None)
    dedupe_key: Mapped[str | None] = mapped_column(String(200), default=None)

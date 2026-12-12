"""Inland trips of a shipment: the truck or rail legs before and after the sea or air leg
(ADR 0350). Child records of the shipment, written only through `ShipmentCoordinator`."""

from __future__ import annotations

import uuid
from datetime import datetime

from sqlalchemy import CheckConstraint, ForeignKey, Integer, String, Text, text
from sqlalchemy.orm import Mapped, mapped_column

from app.core.shipment_constants import TripLeg, TripStatus
from app.db.base import (
    AuditMixin,
    Base,
    TenantMixin,
    TimestampMixin,
    UUIDPrimaryKeyMixin,
    VersionMixin,
    enum_check,
)


class InlandTrip(UUIDPrimaryKeyMixin, TenantMixin, TimestampMixin, AuditMixin, VersionMixin, Base):
    __tablename__ = "inland_trips"
    __table_args__ = (
        enum_check("leg", TripLeg),
        enum_check("status", TripStatus),
        CheckConstraint(
            "transporter_party_id IS NOT NULL OR transporter_name IS NOT NULL",
            name="has_transporter",
        ),
        # #639: the trip's destination address, pack-neutral (an ISO 3166-2 subdivision code).
        CheckConstraint(
            "to_region IS NULL OR to_region ~ '^[A-Z]{2}-[A-Z0-9]{1,3}$'", name="to_region_format"
        ),
        CheckConstraint("distance_km IS NULL OR distance_km >= 0", name="distance_km_non_negative"),
    )

    shipment_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("shipments.id"), index=True)
    leg: Mapped[str] = mapped_column(String(16))
    transporter_party_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("parties.id"), default=None
    )
    transporter_name: Mapped[str | None] = mapped_column(String(200), default=None)
    vehicle_number: Mapped[str | None] = mapped_column(String(30), default=None)
    driver_name: Mapped[str | None] = mapped_column(String(120), default=None)
    driver_phone: Mapped[str | None] = mapped_column(String(32), default=None)
    consignment_note_no: Mapped[str | None] = mapped_column(String(60), default=None)
    # The country's transport permit (an e-way bill, a CMR note ...): the number and its validity.
    # Which permit applies is pack data; here it is only recorded.
    transport_permit_no: Mapped[str | None] = mapped_column(String(60), default=None)
    transport_permit_valid_until: Mapped[datetime | None] = mapped_column(default=None)
    from_place: Mapped[str] = mapped_column(String(200))
    to_place: Mapped[str] = mapped_column(String(200))
    planned_departure_at: Mapped[datetime | None] = mapped_column(default=None)
    departed_at: Mapped[datetime | None] = mapped_column(default=None)
    arrived_at: Mapped[datetime | None] = mapped_column(default=None)
    status: Mapped[str] = mapped_column(
        String(16), default=TripStatus.PLANNED.value, server_default=text("'planned'")
    )
    notes: Mapped[str | None] = mapped_column(Text, default=None)
    # #639: where the trip ends (a port of exit, an ICD ...), typed by the person: the postal code,
    # the ISO 3166-2 subdivision ("IN-GJ") and the road distance. Which permit needs them, and the
    # country's own shapes, are pack data (the IN e-way bill file checks a 6-digit PIN).
    to_postal_code: Mapped[str | None] = mapped_column(String(16), default=None)
    to_region: Mapped[str | None] = mapped_column(String(6), default=None)
    distance_km: Mapped[int | None] = mapped_column(Integer, default=None)


class InlandTripContainer(TenantMixin, Base):
    """A container carried on a trip."""

    __tablename__ = "inland_trip_containers"

    trip_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("inland_trips.id", ondelete="CASCADE"), primary_key=True
    )
    container_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("containers.id"), primary_key=True, index=True
    )

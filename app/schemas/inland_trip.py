"""Inland trip schemas: the truck or rail legs of a shipment (ADR 0350)."""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Annotated, Any

from pydantic import (
    AwareDatetime,
    BaseModel,
    ConfigDict,
    Field,
    StringConstraints,
    field_validator,
    model_validator,
)

from app.core.shipment_constants import TripLeg, TripStatus
from app.schemas.common import StrictModel
from app.schemas.money import Notes


def _text(max_length: int) -> Any:
    return StringConstraints(strip_whitespace=True, min_length=1, max_length=max_length)


Place = Annotated[str, _text(200)]
TransporterName = Annotated[str, StringConstraints(strip_whitespace=True, max_length=200)]
VehicleNumber = Annotated[str, _text(30)]
DriverName = Annotated[str, _text(120)]
DriverPhone = Annotated[str, _text(32)]
DocumentNumber = Annotated[str, _text(60)]
ContainerIds = Annotated[list[uuid.UUID], Field(max_length=100)]
# #639: the trip's destination address. Pack-neutral shapes only; a pack checks its own (the IN
# e-way bill file wants a 6-digit PIN and an `IN-xx` state).
PostalCode = Annotated[
    str,
    StringConstraints(
        strip_whitespace=True,
        to_upper=True,
        min_length=1,
        max_length=16,
        pattern=r"^[A-Za-z0-9 -]+$",
    ),
]
# An ISO 3166-2 subdivision code ("IN-GJ"); upper-cased after the (case-blind) pattern check.
Region = Annotated[
    str,
    StringConstraints(
        strip_whitespace=True, to_upper=True, pattern=r"^[A-Za-z]{2}-[A-Za-z0-9]{1,3}$"
    ),
]
DistanceKm = Annotated[int, Field(ge=0, le=10000)]

# Fields a PATCH may not clear: the database requires them.
_REQUIRED_ON_UPDATE = ("leg", "from_place", "to_place", "status", "container_ids")


def _blank_name_is_none(value: str | None) -> str | None:
    """A blank transporter name is no name, so the ticket's `trip_transporter_missing` answers."""
    return value or None


class InlandTripCreate(StrictModel):
    """A trip is always created `planned`; later statuses come from PATCH."""

    leg: TripLeg
    transporter_party_id: uuid.UUID | None = None
    transporter_name: TransporterName | None = None
    vehicle_number: VehicleNumber | None = None
    driver_name: DriverName | None = None
    driver_phone: DriverPhone | None = None
    consignment_note_no: DocumentNumber | None = None
    transport_permit_no: DocumentNumber | None = None
    transport_permit_valid_until: AwareDatetime | None = None
    from_place: Place
    to_place: Place
    planned_departure_at: AwareDatetime | None = None
    notes: Notes | None = None
    container_ids: ContainerIds = Field(default_factory=list)
    to_postal_code: PostalCode | None = None  # --- #639
    to_region: Region | None = None
    distance_km: DistanceKm | None = None

    _name = field_validator("transporter_name")(_blank_name_is_none)

    @model_validator(mode="after")
    def _distinct_containers(self) -> InlandTripCreate:
        if len(set(self.container_ids)) != len(self.container_ids):
            raise ValueError("A container can be listed once on a trip.")
        return self


class InlandTripUpdate(StrictModel):
    """Any writable field; only the fields sent change."""

    leg: TripLeg | None = None
    transporter_party_id: uuid.UUID | None = None
    transporter_name: TransporterName | None = None
    vehicle_number: VehicleNumber | None = None
    driver_name: DriverName | None = None
    driver_phone: DriverPhone | None = None
    consignment_note_no: DocumentNumber | None = None
    transport_permit_no: DocumentNumber | None = None
    transport_permit_valid_until: AwareDatetime | None = None
    from_place: Place | None = None
    to_place: Place | None = None
    planned_departure_at: AwareDatetime | None = None
    departed_at: AwareDatetime | None = None
    arrived_at: AwareDatetime | None = None
    status: TripStatus | None = None
    notes: Notes | None = None
    container_ids: ContainerIds | None = None
    to_postal_code: PostalCode | None = None  # --- #639 (null clears)
    to_region: Region | None = None
    distance_km: DistanceKm | None = None

    _name = field_validator("transporter_name")(_blank_name_is_none)

    @model_validator(mode="after")
    def _checked(self) -> InlandTripUpdate:
        for name in _REQUIRED_ON_UPDATE:
            if name in self.model_fields_set and getattr(self, name) is None:
                raise ValueError(f"{name} can't be cleared.")
        if self.container_ids is not None and len(set(self.container_ids)) != len(
            self.container_ids
        ):
            raise ValueError("A container can be listed once on a trip.")
        return self


class InlandTripRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    shipment_id: uuid.UUID
    leg: TripLeg
    transporter_party_id: uuid.UUID | None
    transporter_name: str | None
    vehicle_number: str | None
    driver_name: str | None
    driver_phone: str | None
    consignment_note_no: str | None
    transport_permit_no: str | None
    transport_permit_valid_until: datetime | None
    container_ids: list[uuid.UUID]
    from_place: str
    to_place: str
    planned_departure_at: datetime | None
    departed_at: datetime | None
    arrived_at: datetime | None
    status: TripStatus
    notes: str | None
    to_postal_code: str | None  # --- #639
    to_region: str | None
    distance_km: int | None
    version: int
    created_at: datetime
    updated_at: datetime

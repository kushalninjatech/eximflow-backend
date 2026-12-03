"""Response schemas for the public reference-data endpoints (`/api/v1/reference/...`)."""

from __future__ import annotations

from decimal import Decimal

from pydantic import BaseModel, ConfigDict, Field

from app.core.reference_constants import (
    ContainerTypeGroup,
    HsLevel,
    IncotermPlaceType,
    IncotermTransportScope,
    PortFunction,
    UnitKind,
)


class _Read(BaseModel):
    model_config = ConfigDict(from_attributes=True, frozen=True)


class CountryRead(_Read):
    iso2: str = Field(examples=["IN"])
    iso3: str = Field(examples=["IND"])
    numeric: str | None = Field(examples=["356"])
    name: str
    region: str | None
    subregion: str | None
    default_currency: str | None = Field(examples=["INR"])
    eu_member: bool
    phone_prefix: str | None = Field(examples=["+91"])


class CurrencyRead(_Read):
    code: str = Field(examples=["USD"])
    numeric: str | None
    name: str
    minor_units: int | None = Field(description="Digits after the decimal point; null if none.")


class PortRead(_Read):
    unlocode: str = Field(examples=["INNSA"])
    name: str
    country_code: str
    subdivision: str | None
    functions: list[PortFunction]
    function_code: str = Field(description="Raw UN/LOCODE function classifier, e.g. '12345---'.")
    iata_code: str | None
    status: str | None = Field(description="UN/LOCODE status code, e.g. AA, AI.")
    # Plain JSON numbers for the map view; NUMERIC(8,5)/(9,5) in the database.
    latitude: float | None
    longitude: float | None
    coordinates_source: str | None
    time_zone: str | None = Field(
        description="IANA zone of the port, derived from its coordinates; null without them.",
        examples=["America/Los_Angeles"],
    )


class IncotermRead(_Read):
    code: str = Field(examples=["FOB"])
    name: str
    version: str
    transport_scope: IncotermTransportScope
    place_type: IncotermPlaceType
    risk_transfer: str
    cost_transfer: str


class UnitRead(_Read):
    code: str = Field(examples=["KGM"])
    name: str
    symbol: str | None
    kind: UnitKind
    factor_to_base: Decimal | None = Field(
        description="Multiply by this to convert into the kind's base unit; null if not fixed."
    )
    is_base: bool


class PackageTypeRead(_Read):
    code: str = Field(examples=["CT"])
    name: str
    numeric_code: str | None


class ContainerTypeRead(_Read):
    code: str = Field(examples=["45G1"])
    description: str
    length_ft: int
    height_ft: Decimal
    teu: Decimal
    type_group: ContainerTypeGroup
    is_reefer: bool
    is_open_top: bool
    is_tank: bool


class ImdgClassRead(_Read):
    code: str = Field(examples=["2.1"])
    class_number: int
    parent_code: str | None
    name: str
    description: str


class HsEntryRead(_Read):
    level: HsLevel
    code: str = Field(examples=["0910"])
    parent_code: str | None = Field(description="Section of a chapter, chapter of a heading.")
    description: str


class TariffLineRead(BaseModel):
    """A national tariff line (ADR 0084): published code, our own short description."""

    model_config = ConfigDict(from_attributes=True)

    country: str
    code: str
    formatted: str
    schedule: str
    hs6: str
    description: str
    unit: str | None
    edition: str

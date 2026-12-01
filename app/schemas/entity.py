"""Legal entities, members' entities, inter-company trades, the group summary and locations
(SET-05, SET-18; ADR 0130)."""

from __future__ import annotations

import uuid
from datetime import date, datetime
from typing import Annotated
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from pydantic import (
    BaseModel,
    BeforeValidator,
    ConfigDict,
    Field,
    StringConstraints,
    field_validator,
    model_validator,
)

from app.core import copy
from app.core.masters_constants import LocationKind
from app.schemas.common import (
    CountryCode,
    CurrencyCode,
    Decimal4,
    Email,
    Name,
    PhoneE164,
    ShortText,
    StrictModel,
)
from app.schemas.company import Address, RegistrationRead


def _code(value: object) -> object:
    return value.strip().upper() if isinstance(value, str) else value


EntityCode = Annotated[
    str, BeforeValidator(_code), StringConstraints(pattern=r"^[A-Z0-9][A-Z0-9-]{0,11}$")
]
LocationCode = Annotated[
    str, BeforeValidator(_code), StringConstraints(pattern=r"^[A-Z0-9][A-Z0-9_-]{0,19}$")
]
Notes = Annotated[str, Field(max_length=2000)]


def valid_timezone(value: str | None) -> str | None:
    if value is None:
        return None
    try:
        ZoneInfo(value)
    except (ZoneInfoNotFoundError, ValueError) as exc:
        raise ValueError(copy.LOCATIONS["timezone_invalid"].format(zone=value)) from exc
    return value


TimeZone = Annotated[str, Field(min_length=1, max_length=64)]

# ---------------------------------------------------------------- legal entities


class EntityCreate(StrictModel):
    code: EntityCode
    legal_name: Name
    trade_name: ShortText | None = None
    registered_address: Address | None = None
    country: CountryCode
    base_currency: CurrencyCode
    timezone: TimeZone = "UTC"
    fiscal_year_start_month: Annotated[int, Field(ge=1, le=12)] = 1
    # The party that stands for this entity in inter-company trades; omitted: one is created
    # (customer and supplier) from the entity's name and country.
    party_id: uuid.UUID | None = None
    notes: Notes | None = None

    _tz = field_validator("timezone")(valid_timezone)


class EntityUpdate(StrictModel):
    code: EntityCode | None = None
    legal_name: Name | None = None
    trade_name: ShortText | None = None
    registered_address: Address | None = None
    country: CountryCode | None = None
    base_currency: CurrencyCode | None = None
    timezone: TimeZone | None = None
    fiscal_year_start_month: Annotated[int, Field(ge=1, le=12)] | None = None
    party_id: uuid.UUID | None = None
    # Only `true`: make this entity the workspace's default (the previous one stops being it).
    is_default: bool | None = None
    notes: Notes | None = None

    _tz = field_validator("timezone")(valid_timezone)

    @model_validator(mode="after")
    def _required_stay_set(self) -> EntityUpdate:
        for name in (
            "code",
            "legal_name",
            "country",
            "base_currency",
            "timezone",
            "fiscal_year_start_month",
        ):
            if name in self.model_fields_set and getattr(self, name) is None:
                raise ValueError(f"{name} can't be empty.")
        if self.is_default is False:
            raise ValueError(copy.ENTITIES["default_unset"])
        return self


class EntityRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    code: str
    legal_name: str
    trade_name: str | None
    registered_address: Address | None
    country: str
    # The country pack that validates its registrations and drives its documents.
    pack: str = ""
    base_currency: str
    timezone: str
    fiscal_year_start_month: int
    is_default: bool
    party_id: uuid.UUID | None
    notes: str | None
    archived_at: datetime | None
    version: int
    created_at: datetime
    updated_at: datetime


class EntityDetail(EntityRead):
    registrations: list[RegistrationRead] = Field(default_factory=list)
    location_count: int = 0
    bank_account_count: int = 0


class MemberEntitiesWrite(StrictModel):
    """The entities a member may work in, home entity first; `null` or empty: every entity."""

    entity_ids: Annotated[list[uuid.UUID], Field(max_length=50)] | None = None


class MemberEntitiesRead(BaseModel):
    member_id: uuid.UUID
    # Empty: every entity (the member isn't limited).
    entity_ids: list[uuid.UUID]
    restricted: bool
    home_entity_id: uuid.UUID | None


# ---------------------------------------------------------------- inter-company


class IntercompanyPurchaseOrderCreate(StrictModel):
    """Options for the mirror purchase order in the buying entity."""

    order_date: date | None = None
    cargo_ready_date: date | None = None
    notes: Notes | None = None


class IntercompanyLinkRead(BaseModel):
    id: uuid.UUID
    sales_order_id: uuid.UUID
    sales_order_ref: str
    purchase_order_id: uuid.UUID
    purchase_order_ref: str
    seller_entity_id: uuid.UUID
    seller_entity_code: str
    buyer_entity_id: uuid.UUID
    buyer_entity_code: str
    currency: str
    total_amount: Decimal4 | None
    created_at: datetime
    created_by: uuid.UUID | None


class SummaryAmount(BaseModel):
    """One measure of one entity in one currency, split external / inter-company."""

    currency: str
    external: Decimal4
    intercompany: Decimal4


class EntitySummary(BaseModel):
    entity_id: uuid.UUID
    code: str
    base_currency: str
    open_sales_orders: list[SummaryAmount]
    open_purchase_orders: list[SummaryAmount]
    receivables: list[SummaryAmount]


class ConsolidatedAmount(BaseModel):
    """External amounts only, converted to the workspace base currency (no double counting)."""

    measure: str
    amount: Decimal4
    # Currencies left out because no rate within 30 days was recorded.
    unconverted: list[SummaryAmount] = Field(default_factory=list)


class GroupSummary(BaseModel):
    base_currency: str
    as_of: date
    entities: list[EntitySummary]
    consolidated: list[ConsolidatedAmount]


# ---------------------------------------------------------------- locations


class LocationCreate(StrictModel):
    code: LocationCode
    name: ShortText
    kind: LocationKind
    line1: Name
    line2: Name | None = None
    city: ShortText
    region: ShortText | None = None
    postal_code: Annotated[str, Field(max_length=32)] | None = None
    country: CountryCode
    # IANA name; default: the entity's time zone.
    timezone: TimeZone | None = None
    phone: PhoneE164 | None = None
    email: Email | None = None
    notes: Notes | None = None
    # Default: the caller's entity, else the workspace's default one.
    entity_id: uuid.UUID | None = None

    _tz = field_validator("timezone")(valid_timezone)


class LocationUpdate(StrictModel):
    code: LocationCode | None = None
    name: ShortText | None = None
    kind: LocationKind | None = None
    line1: Name | None = None
    line2: Name | None = None
    city: ShortText | None = None
    region: ShortText | None = None
    postal_code: Annotated[str, Field(max_length=32)] | None = None
    country: CountryCode | None = None
    timezone: TimeZone | None = None
    phone: PhoneE164 | None = None
    email: Email | None = None
    notes: Notes | None = None

    _tz = field_validator("timezone")(valid_timezone)

    @model_validator(mode="after")
    def _required_stay_set(self) -> LocationUpdate:
        for name in ("code", "name", "kind", "line1", "city", "country", "timezone"):
            if name in self.model_fields_set and getattr(self, name) is None:
                raise ValueError(f"{name} can't be empty.")
        return self


class LocationRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    entity_id: uuid.UUID
    code: str
    name: str
    kind: LocationKind
    kind_label: str = ""
    line1: str
    line2: str | None
    city: str
    region: str | None
    postal_code: str | None
    country: str
    timezone: str
    phone: str | None
    email: str | None
    notes: str | None
    archived_at: datetime | None
    version: int
    created_at: datetime
    updated_at: datetime


class LocationDetail(LocationRead):
    registrations: list[RegistrationRead] = Field(default_factory=list)

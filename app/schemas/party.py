"""Party, address and contact request/response schemas."""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Annotated

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from app.core.constants import AddressKind, Channel, PartyRole
from app.schemas.common import (
    CountryCode,
    CurrencyCode,
    Decimal4,
    Email,
    EmailDomain,
    Name,
    PhoneE164,
    PositiveMoney,
    ShortText,
    StrictModel,
    TaxId,
)

Roles = Annotated[list[PartyRole], Field(min_length=1, max_length=len(PartyRole))]


def _unique_roles(roles: list[PartyRole] | None) -> list[PartyRole] | None:
    if roles is None:
        return None
    seen: list[PartyRole] = []
    for r in roles:
        if r not in seen:
            seen.append(r)
    return seen


class _CreditLimit(StrictModel):
    credit_limit_amount: PositiveMoney | None = None
    credit_limit_currency: CurrencyCode | None = None

    @model_validator(mode="after")
    def _limit_has_currency(self) -> _CreditLimit:
        touched = {"credit_limit_amount", "credit_limit_currency"} & self.model_fields_set
        if touched and (self.credit_limit_amount is None) != (self.credit_limit_currency is None):
            raise ValueError("Set the credit limit amount and its currency together.")
        return self


class PartyCreate(_CreditLimit):
    legal_name: Name
    display_name: ShortText | None = None
    roles: Roles
    country: CountryCode
    tax_ids: Annotated[list[TaxId], Field(max_length=10)] = Field(default_factory=list)
    email_domains: Annotated[list[EmailDomain], Field(max_length=20)] = Field(default_factory=list)
    website: Annotated[str, Field(max_length=300)] | None = None
    default_currency: CurrencyCode | None = None
    payment_terms_days: Annotated[int, Field(ge=0, le=365)] | None = None
    preferred_channel: Channel | None = None
    language: Annotated[str, Field(min_length=2, max_length=16)] | None = None
    notes: Annotated[str, Field(max_length=5000)] | None = None

    @field_validator("roles")
    @classmethod
    def _dedupe_roles(cls, v: list[PartyRole] | None) -> list[PartyRole] | None:
        return _unique_roles(v)


class PartyUpdate(_CreditLimit):
    legal_name: Name | None = None
    display_name: ShortText | None = None
    roles: Roles | None = None
    country: CountryCode | None = None
    tax_ids: Annotated[list[TaxId], Field(max_length=10)] | None = None
    email_domains: Annotated[list[EmailDomain], Field(max_length=20)] | None = None
    website: Annotated[str, Field(max_length=300)] | None = None
    default_currency: CurrencyCode | None = None
    payment_terms_days: Annotated[int, Field(ge=0, le=365)] | None = None
    preferred_channel: Channel | None = None
    language: Annotated[str, Field(min_length=2, max_length=16)] | None = None
    notes: Annotated[str, Field(max_length=5000)] | None = None
    is_active: bool | None = None

    @field_validator("roles")
    @classmethod
    def _dedupe_roles(cls, v: list[PartyRole] | None) -> list[PartyRole] | None:
        return _unique_roles(v)

    @model_validator(mode="after")
    def _required_stay_set(self) -> PartyUpdate:
        for name in ("legal_name", "roles", "country"):
            if name in self.model_fields_set and getattr(self, name) is None:
                raise ValueError(f"{name} can't be empty.")
        return self


class PartyRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    legal_name: str
    display_name: str | None
    roles: list[PartyRole]
    country: str
    tax_ids: list[TaxId]
    email_domains: list[str]
    website: str | None
    default_currency: str | None
    payment_terms_days: int | None
    credit_limit_amount: Decimal4 | None
    credit_limit_currency: str | None
    preferred_channel: Channel | None
    language: str | None
    notes: str | None
    is_active: bool
    version: int
    created_at: datetime
    updated_at: datetime
    # Set while archived (ADR 0074); archived parties appear only with `include_archived`.
    archived_at: datetime | None = None


class AddressCreate(StrictModel):
    kind: AddressKind
    line1: Name
    line2: Name | None = None
    city: ShortText
    region: ShortText | None = None
    postal_code: Annotated[str, Field(max_length=32)] | None = None
    country: CountryCode
    is_default: bool = False


class AddressUpdate(StrictModel):
    kind: AddressKind | None = None
    line1: Name | None = None
    line2: Name | None = None
    city: ShortText | None = None
    region: ShortText | None = None
    postal_code: Annotated[str, Field(max_length=32)] | None = None
    country: CountryCode | None = None
    is_default: bool | None = None


class AddressRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    party_id: uuid.UUID
    kind: AddressKind
    line1: str
    line2: str | None
    city: str
    region: str | None
    postal_code: str | None
    country: str
    is_default: bool


class ContactCreate(StrictModel):
    name: ShortText
    title: ShortText | None = None
    email: Email | None = None
    phone: PhoneE164 | None = None
    whatsapp: PhoneE164 | None = None
    preferred_channel: Channel | None = None
    language: Annotated[str, Field(min_length=2, max_length=16)] | None = None
    is_primary: bool = False
    notes: Annotated[str, Field(max_length=5000)] | None = None

    @model_validator(mode="after")
    def _reachable(self) -> ContactCreate:
        if not (self.email or self.phone or self.whatsapp):
            raise ValueError("Add at least an email, phone or WhatsApp number.")
        return self


class ContactUpdate(StrictModel):
    name: ShortText | None = None
    title: ShortText | None = None
    email: Email | None = None
    phone: PhoneE164 | None = None
    whatsapp: PhoneE164 | None = None
    preferred_channel: Channel | None = None
    language: Annotated[str, Field(min_length=2, max_length=16)] | None = None
    is_primary: bool | None = None
    notes: Annotated[str, Field(max_length=5000)] | None = None


class ContactRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    party_id: uuid.UUID
    name: str
    title: str | None
    email: str | None
    phone: str | None
    whatsapp: str | None
    preferred_channel: Channel | None
    language: str | None
    is_primary: bool
    notes: str | None
    archived_at: datetime | None = None


class PartyDetail(PartyRead):
    addresses: list[AddressRead]
    contacts: list[ContactRead]

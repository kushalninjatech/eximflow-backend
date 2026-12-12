"""Lead sources (settings) and the lead block an enquiry made from a lead carries (#316)."""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, StringConstraints, field_validator

from app.core.order_constants import (
    LeadAuthMode,
    LeadField,
    LeadFieldMapPreset,
    LeadIntakeStatus,
    LeadSourceKind,
)
from app.schemas.common import StrictModel

SourceName = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=120)]
MarketplaceCode = Annotated[
    str,
    StringConstraints(
        strip_whitespace=True, to_lower=True, min_length=1, max_length=32, pattern=r"^[a-z0-9_-]+$"
    ),
]
SenderKey = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=120)]
FieldMap = Annotated[dict[LeadField, SenderKey], Field(min_length=1)]

# How much of each lead value is kept (characters).
LEAD_LIMITS: dict[LeadField, int] = {
    LeadField.CONTACT_NAME: 200,
    LeadField.COMPANY: 200,
    LeadField.EMAIL: 320,
    LeadField.PHONE: 64,
    LeadField.COUNTRY: 64,
    LeadField.MESSAGE: 4000,
    LeadField.PRODUCT: 500,
    LeadField.QUANTITY: 200,
    LeadField.SOURCE_REF: 128,
}


class LeadSourceCreate(StrictModel):
    name: SourceName
    kind: LeadSourceKind
    marketplace: MarketplaceCode | None = None
    auth_mode: LeadAuthMode = LeadAuthMode.HMAC
    # The field map to start from when `field_map` isn't given (default: the generic form).
    preset: LeadFieldMapPreset | None = None
    field_map: FieldMap | None = None
    default_owner_id: uuid.UUID | None = None
    enabled: bool = True


class LeadSourceUpdate(StrictModel):
    name: SourceName | None = None
    kind: LeadSourceKind | None = None
    marketplace: MarketplaceCode | None = None
    auth_mode: LeadAuthMode | None = None
    field_map: FieldMap | None = None
    default_owner_id: uuid.UUID | None = None
    enabled: bool | None = None

    @field_validator("name", "kind", "auth_mode", "field_map", "enabled")
    @classmethod
    def _not_emptied(cls, value: object) -> object:
        if value is None:
            raise ValueError("This can't be empty.")
        return value


class LeadSourceRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    name: str
    kind: LeadSourceKind
    marketplace: str | None
    auth_mode: LeadAuthMode
    field_map: dict[str, str]
    default_owner_id: uuid.UUID | None
    enabled: bool
    # Where the website form or marketplace posts its leads (under /api/v1).
    intake_path: str
    # Whether a signing secret exists (it is never shown again after create or rotate).
    has_secret: bool
    last_lead_at: datetime | None
    archived_at: datetime | None
    version: int
    created_at: datetime
    updated_at: datetime


class LeadSourceSecret(LeadSourceRead):
    """Returned once, by create and rotate: `secret` signs deliveries (`X-EximFlow-Signature:
    sha256=<hex HMAC-SHA256 of the raw body>`)."""

    secret: str


class LeadSecret(BaseModel):
    """`POST /lead-sources/{id}/rotate-secret`: the new secret, shown once."""

    secret: str


class LeadBlock(BaseModel):
    """What the lead said, stored as data and shown as "From the lead (not verified)". It never
    creates or matches a party; a member converts the enquiry by choosing the customer."""

    contact_name: str | None = None
    company: str | None = None
    email: str | None = None
    phone: str | None = None
    country: str | None = None
    message: str | None = None
    product: str | None = None
    quantity: str | None = None
    source_ref: str | None = None
    # The lead source's name when the lead arrived (kept if the source is renamed later).
    source_name: str | None = None
    # How it arrived: the public intake URL or a CSV import.
    via: Literal["intake", "import"] = "intake"
    verified: Literal[False] = False


class LeadIntakeReceipt(BaseModel):
    status: LeadIntakeStatus

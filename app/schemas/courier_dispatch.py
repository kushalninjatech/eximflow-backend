"""Courier dispatches of original documents (ADR 0357, DOC-11).

Which documents and which document set may be on a dispatch (the shipment's own) and a courier
`other` without a name are the service's 422 `dispatch_document_foreign` / `dispatch_set_foreign` /
`courier_name_required`, not generic schema errors; a status that goes back is 409
`dispatch_transition_invalid`.
"""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Annotated

from pydantic import AwareDatetime, BaseModel, Field, StringConstraints, model_validator

from app.core.courier_constants import MAX_CONTENT_ROWS, MAX_COUNT, Courier, DispatchStatus
from app.schemas.common import CountryCode, StrictModel
from app.schemas.money import Notes
from app.schemas.pagination import Page

Awb = Annotated[
    str,
    StringConstraints(
        strip_whitespace=True, min_length=4, max_length=40, pattern=r"^[A-Za-z0-9-]+$"
    ),
]
CourierName = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=80)]
RecipientName = Annotated[
    str, StringConstraints(strip_whitespace=True, min_length=1, max_length=200)
]
Label = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=200)]
Count = Annotated[int, Field(ge=0, le=MAX_COUNT)]


class DispatchContent(StrictModel):
    """One line of what was inside: a document of the shipment, or free text (a covering letter)."""

    document_id: uuid.UUID | None = None
    label: Label
    originals: Count = 1
    copies: Count = 0

    @model_validator(mode="after")
    def _something_is_sent(self) -> DispatchContent:
        if self.originals + self.copies < 1:
            raise ValueError("Send at least one original or one copy of each line.")
        return self


Contents = Annotated[list[DispatchContent], Field(min_length=1, max_length=MAX_CONTENT_ROWS)]


class CourierDispatchCreate(StrictModel):
    shipment_id: uuid.UUID
    document_set_id: uuid.UUID | None = None
    courier: Courier
    courier_name: CourierName | None = None
    awb: Awb
    # A party from master data, or just a name; the country is always needed.
    recipient_party_id: uuid.UUID | None = None
    recipient_name: RecipientName | None = None
    recipient_country: CountryCode
    contents: Contents
    note: Notes | None = None


class CourierDispatchUpdate(StrictModel):
    """Fields left out stay as they are; `contents`, when sent, replaces the whole list.
    `status` moves forward only; `sent_at` / `delivered_at` default to now when the status
    stamps them and can be given to record the real time."""

    document_set_id: uuid.UUID | None = None
    courier: Courier | None = None
    courier_name: CourierName | None = None
    awb: Awb | None = None
    recipient_party_id: uuid.UUID | None = None
    recipient_name: RecipientName | None = None
    recipient_country: CountryCode | None = None
    contents: Contents | None = None
    status: DispatchStatus | None = None
    sent_at: AwareDatetime | None = None
    delivered_at: AwareDatetime | None = None
    note: Notes | None = None


class DispatchContentRead(BaseModel):
    document_id: uuid.UUID | None
    label: str
    originals: int
    copies: int


class CourierDispatchRead(BaseModel):
    id: uuid.UUID
    shipment_id: uuid.UUID
    shipment_ref: str
    document_set_id: uuid.UUID | None
    courier: Courier
    courier_name: str | None
    awb: str
    recipient_party_id: uuid.UUID | None
    recipient_name: str
    recipient_country: str
    contents: list[DispatchContentRead]
    status: DispatchStatus
    sent_at: datetime | None
    delivered_at: datetime | None
    tracking_url: str | None
    note: str | None
    version: int
    created_at: datetime
    updated_at: datetime
    archived_at: datetime | None


CourierDispatchPage = Page[CourierDispatchRead]

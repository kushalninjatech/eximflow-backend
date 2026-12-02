"""KYC files of a party (PTY-03i, PTY-13; ADR 0131)."""

from __future__ import annotations

import uuid
from datetime import date, datetime
from typing import Annotated

from pydantic import BaseModel, ConfigDict, Field, model_validator

from app.core import copy
from app.core.masters_constants import KycDocumentKind, KycStatus, PartyKycStatus
from app.schemas.common import CountryCode, ShortText, StrictModel

KycNumber = Annotated[str, Field(min_length=1, max_length=100)]
Notes = Annotated[str, Field(max_length=2000)]


class KycDocumentCreate(StrictModel):
    kind: KycDocumentKind
    title: ShortText | None = None
    number: KycNumber | None = None
    issuer: ShortText | None = None
    issuing_country: CountryCode | None = None
    issued_on: date | None = None
    expires_on: date | None = None
    # The file, uploaded to the party first (`POST /files?subject_type=party`).
    document_id: uuid.UUID | None = None
    notes: Notes | None = None

    @model_validator(mode="after")
    def _dates(self) -> KycDocumentCreate:
        if self.issued_on and self.expires_on and self.expires_on < self.issued_on:
            raise ValueError(copy.KYC["dates"])
        return self


class KycDocumentUpdate(StrictModel):
    title: ShortText | None = None
    number: KycNumber | None = None
    issuer: ShortText | None = None
    issuing_country: CountryCode | None = None
    issued_on: date | None = None
    expires_on: date | None = None
    document_id: uuid.UUID | None = None
    notes: Notes | None = None

    @model_validator(mode="after")
    def _something(self) -> KycDocumentUpdate:
        if not self.model_fields_set:
            raise ValueError("Say what changes.")
        return self


class KycDocumentRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    party_id: uuid.UUID
    party_name: str | None = None
    kind: KycDocumentKind
    kind_label: str = ""
    title: str | None
    number: str | None
    issuer: str | None
    issuing_country: str | None
    issued_on: date | None
    expires_on: date | None
    status: KycStatus = KycStatus.VALID
    status_label: str = ""
    days_to_expiry: int | None = None
    document_id: uuid.UUID | None
    notes: str | None
    archived_at: datetime | None
    version: int
    created_at: datetime
    updated_at: datetime


class PartyKycRead(BaseModel):
    """A party's KYC files and its KYC status (the worst of its live files)."""

    party_id: uuid.UUID
    kyc_status: PartyKycStatus
    kyc_status_label: str
    items: list[KycDocumentRead]

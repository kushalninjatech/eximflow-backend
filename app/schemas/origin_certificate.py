"""Certificates of origin per shipment (ADR 0359; DOC-14, PRN-12)."""

from __future__ import annotations

import uuid
from datetime import date, datetime
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, StringConstraints, field_validator

from app.models.origin_certificate import OriginCertificateStatus as OriginCertificateStatus
from app.packs.origin import OriginKind as OriginKind
from app.schemas.common import CountryCode, StrictModel
from app.schemas.money import Reason

FormCode = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=30)]
FormName = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=160)]
AgreementCode = Annotated[
    str, StringConstraints(strip_whitespace=True, min_length=1, max_length=30)
]
Criterion = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=10)]
Ref60 = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=60)]
WorksheetRef = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=80)]
MAX_LINES = 500


class OriginCertificateLineIn(StrictModel):
    """A shipment line the certificate covers. `origin_country` defaults from the line, then its
    product; `origin_criterion` is the agreement's criterion code (preferential only)."""

    shipment_line_id: uuid.UUID
    origin_country: CountryCode | None = None
    origin_criterion: Criterion | None = None


def _unique_lines(lines: list[OriginCertificateLineIn]) -> list[OriginCertificateLineIn]:
    ids = [line.shipment_line_id for line in lines]
    if len(ids) != len(set(ids)):
        raise ValueError("each shipment line may appear once")
    return lines


class OriginCertificateCreate(StrictModel):
    """`exporting_country` and `importing_country` default to the shipment's origin and
    destination. `form_code` must be one the exporting country's pack lists, when it lists any."""

    kind: OriginKind
    form_code: FormCode
    form_name: FormName
    agreement_code: AgreementCode | None = None
    issuing_body_party_id: uuid.UUID | None = None
    exporting_country: CountryCode | None = None
    importing_country: CountryCode | None = None
    worksheet_ref: WorksheetRef | None = None
    lines: Annotated[list[OriginCertificateLineIn], Field(min_length=1, max_length=MAX_LINES)]

    @field_validator("lines")
    @classmethod
    def _unique(cls, lines: list[OriginCertificateLineIn]) -> list[OriginCertificateLineIn]:
        return _unique_lines(lines)


class OriginCertificateUpdate(StrictModel):
    """Form, agreement, countries, issuing body and lines change only in `draft`; the worksheet
    reference until the certificate is cancelled. `lines` replaces the whole set."""

    kind: OriginKind | None = None
    form_code: FormCode | None = None
    form_name: FormName | None = None
    agreement_code: AgreementCode | None = None
    issuing_body_party_id: uuid.UUID | None = None
    exporting_country: CountryCode | None = None
    importing_country: CountryCode | None = None
    worksheet_ref: WorksheetRef | None = None
    lines: (
        Annotated[list[OriginCertificateLineIn], Field(min_length=1, max_length=MAX_LINES)] | None
    ) = None

    @field_validator("lines")
    @classmethod
    def _unique(
        cls, lines: list[OriginCertificateLineIn] | None
    ) -> list[OriginCertificateLineIn] | None:
        return _unique_lines(lines) if lines is not None else None


class ToApplied(StrictModel):
    to: Literal["applied"]
    applied_on: date
    application_ref: Ref60 | None = None


class ToIssued(StrictModel):
    to: Literal["issued"]
    certificate_no: Ref60
    issued_on: date
    # The issued certificate, uploaded as a document of type COO_CERT.
    issued_document_id: uuid.UUID | None = None


class ToRejected(StrictModel):
    to: Literal["rejected"]
    reason: Reason


class OriginCertificateToCancelled(StrictModel):
    to: Literal["cancelled"]
    reason: Reason


OriginCertificateTransition = Annotated[
    ToApplied | ToIssued | ToRejected | OriginCertificateToCancelled, Field(discriminator="to")
]


class OriginCertificateLineRead(BaseModel):
    shipment_line_id: uuid.UUID
    line_no: int
    description: str
    hs_code: str | None
    origin_country: str
    origin_criterion: str | None


class OriginCertificateRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    shipment_id: uuid.UUID
    kind: OriginKind
    form_code: str
    form_name: str
    agreement_code: str | None
    issuing_body_party_id: uuid.UUID | None
    issuing_body_name: str | None
    exporting_country: str
    importing_country: str
    status: OriginCertificateStatus
    applied_on: date | None
    application_ref: str | None
    certificate_no: str | None
    issued_on: date | None
    issued_document_id: uuid.UUID | None
    reason: str | None
    worksheet_ref: str | None
    lines: list[OriginCertificateLineRead]
    version: int
    created_at: datetime
    updated_at: datetime
    archived_at: datetime | None


class OriginFormSpec(BaseModel):
    """A certificate-of-origin form the exporting country's pack lists."""

    code: str
    name: str
    kind: OriginKind
    agreement_code: str | None
    issuing_body_kind: str
    verified: bool
    # --- #645 the criteria the form's origin criterion box accepts, and whether the exporter
    # issues it (ADR 0713)
    criteria: list[str] = []
    self_certified: bool = False
    # --- end #645

"""Legalisation jobs (ADR 0361, DOC-15): field names match the frontend's `LegalisationJob`.

Fees are `{"amount", "currency"}` (`MoneyRead`: 4 decimals on reads). Whether a currency is a real
ISO 4217 code, the order of steps and the dates are checked by the service, which answers the
ticket's 422 codes.
"""

from __future__ import annotations

import uuid
from datetime import date, datetime
from typing import Annotated

from pydantic import BaseModel, Field, StringConstraints, model_validator

from app.core.legalisation_constants import (
    MAX_DOCUMENTS,
    MAX_STEPS,
    JobStatus,
    LegalisationStep,
    StepStatus,
)
from app.schemas.approval import MoneyRead
from app.schemas.common import CountryCode, DecimalIn, StrictModel

__all__ = [
    "LegalisationCreate",
    "LegalisationDocumentRead",
    "LegalisationJobRead",
    "LegalisationStepIn",
    "LegalisationStepRead",
    "LegalisationStepUpdate",
    "LegalisationUpdate",
    "MoneyRead",
]

# Upper-cased here; whether it is an ISO 4217 code is the service's 422 `legalisation_currency`.
CurrencyIn = Annotated[
    str, StringConstraints(strip_whitespace=True, to_upper=True, min_length=1, max_length=8)
]
Authority = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=200)]
Reference = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=80)]
NoteIn = Annotated[str, StringConstraints(strip_whitespace=True, max_length=5000)]
ReasonIn = Annotated[str, StringConstraints(strip_whitespace=True, max_length=500)]
FeeAmount = Annotated[DecimalIn, Field(ge=0, max_digits=18, decimal_places=4)]


class FeeIn(StrictModel):
    amount: FeeAmount
    currency: CurrencyIn


class LegalisationStepIn(StrictModel):
    kind: LegalisationStep
    authority_name: Authority | None = None


class LegalisationCreate(StrictModel):
    document_ids: Annotated[list[uuid.UUID], Field(min_length=1, max_length=MAX_DOCUMENTS)]
    destination_country: CountryCode | None = None
    needed_by: date | None = None
    # Left out: the steps come from the buyer's rules for these documents (editable defaults).
    steps: Annotated[list[LegalisationStepIn], Field(min_length=1, max_length=MAX_STEPS)] | None = (
        None
    )
    note: NoteIn | None = None


class LegalisationUpdate(StrictModel):
    needed_by: date | None = None
    note: NoteIn | None = None
    document_ids: (
        Annotated[list[uuid.UUID], Field(min_length=1, max_length=MAX_DOCUMENTS)] | None
    ) = None
    # Replaces the whole chain; only while every step is still pending (422 `steps_locked`).
    steps: Annotated[list[LegalisationStepIn], Field(min_length=1, max_length=MAX_STEPS)] | None = (
        None
    )

    @model_validator(mode="after")
    def _no_null_lists(self) -> LegalisationUpdate:
        for name in ("document_ids", "steps"):
            if name in self.model_fields_set and getattr(self, name) is None:
                raise ValueError(f"{name} can't be empty.")
        return self


class LegalisationStepUpdate(StrictModel):
    status: StepStatus | None = None
    submitted_on: date | None = None
    done_on: date | None = None
    reference: Reference | None = None
    # Sent as null: the fee is cleared.
    fee: FeeIn | None = None
    authority_name: Authority | None = None
    reason: ReasonIn | None = None

    @model_validator(mode="after")
    def _status_not_null(self) -> LegalisationStepUpdate:
        if "status" in self.model_fields_set and self.status is None:
            raise ValueError("status can't be empty.")
        return self


class LegalisationDocumentRead(BaseModel):
    document_id: uuid.UUID
    document_type_code: str
    doc_number: str | None


class LegalisationStepRead(BaseModel):
    id: uuid.UUID
    position: int
    kind: LegalisationStep
    authority_name: str | None
    status: StepStatus
    submitted_on: date | None
    done_on: date | None
    reference: str | None
    fee: MoneyRead | None
    reason: str | None


class LegalisationJobRead(BaseModel):
    id: uuid.UUID
    shipment_id: uuid.UUID
    destination_country: str
    needed_by: date | None
    status: JobStatus
    documents: list[LegalisationDocumentRead]
    steps: list[LegalisationStepRead]
    # Sum of the step fees when they share one currency; null when none, or when they differ.
    fees_total: MoneyRead | None
    note: str | None
    version: int
    created_at: datetime
    updated_at: datetime
    archived_at: datetime | None

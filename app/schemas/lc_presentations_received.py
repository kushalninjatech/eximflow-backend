"""Presentations received under an import LC (#350, ADR 0397 §9): what the bank's notice says, our
decision, and the payable it leads to."""

from __future__ import annotations

import uuid
from datetime import date, datetime
from enum import StrEnum
from typing import Annotated

from pydantic import BaseModel, ConfigDict, Field, PrivateAttr, StringConstraints

from app.core.rules_constants import LCPresentationReceivedStatus
from app.schemas.common import CurrencyCode, Decimal4, StrictModel
from app.schemas.money import Money

Reference = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=64)]
DocType = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=64)]
Code = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=64)]
Text = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=1000)]
# Checked in the service (422 `reason_required` when missing or blank).
ReasonIn = Annotated[str, StringConstraints(strip_whitespace=True, max_length=500)]


class PresentedDocument(StrictModel):
    """A document type in the presentation and how many originals/copies came."""

    type: DocType
    count: int = Field(ge=1, le=999)


class PresentationDiscrepancy(StrictModel):
    """A discrepancy the bank lists (its code when it gives one)."""

    code: Code | None = None
    description: Text


class LCPresentationReceivedCreate(StrictModel):
    reference: Reference
    notified_on: date
    amount: Money
    currency: CurrencyCode
    documents: list[PresentedDocument] = Field(default_factory=list, max_length=100)
    discrepancies: list[PresentationDiscrepancy] = Field(default_factory=list, max_length=100)
    # The bank's stated deadline for our decision (never computed).
    decision_due_on: date | None = None


class LCPresentationReceivedUpdate(StrictModel):
    """PATCH: only the fields sent change (only while `received`)."""

    reference: Reference | None = None
    notified_on: date | None = None
    amount: Money | None = None
    currency: CurrencyCode | None = None
    documents: list[PresentedDocument] | None = Field(default=None, max_length=100)
    discrepancies: list[PresentationDiscrepancy] | None = Field(default=None, max_length=100)
    decision_due_on: date | None = None


class PresentationDecision(StrEnum):
    ACCEPT = "accept"
    REFUSE = "refuse"


class LCPresentationDecideIn(StrictModel):
    decision: PresentationDecision
    reason: ReasonIn | None = None


class LCPresentationPayableIn(StrictModel):
    # Optional in the schema so the service answers 422 `due_date_required`.
    due_date: date | None = None


class LCPresentationCancelIn(StrictModel):
    reason: ReasonIn | None = None


class LCPresentationReceivedRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    letter_of_credit_id: uuid.UUID
    lc_number: str | None
    reference: str
    notified_on: date
    amount: Decimal4
    currency: str
    documents: list[PresentedDocument]
    discrepancies: list[PresentationDiscrepancy]
    discrepant: bool
    # #635: received / under_review only (else null); may be negative; in the LC's currency.
    available_balance: Decimal4 | None
    # amount > available_balance (False when available_balance is null).
    exceeds_available: bool
    decision_due_on: date | None
    status: LCPresentationReceivedStatus
    decision_reason: str | None
    decided_at: datetime | None
    approval_id: uuid.UUID | None
    due_date: date | None
    outgoing_payment_id: uuid.UUID | None
    outgoing_payment_ref: str | None
    version: int
    created_at: datetime
    updated_at: datetime


class LCPresentationUnderReview(BaseModel):
    """202 to `accept` with discrepancies: the approval that will accept the documents."""

    approval_id: uuid.UUID
    status: LCPresentationReceivedStatus
    # The presentation's version, for the response's ETag (not in the body).
    _version: int = PrivateAttr(default=0)

    def set_version(self, version: int) -> None:
        self._version = version

    @property
    def version(self) -> int:
        return self._version

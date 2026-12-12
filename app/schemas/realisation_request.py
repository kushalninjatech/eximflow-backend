"""Extension, write-off and reduction requests (ADR 0375, RLS-05): field names match the
frontend's `RealisationRequest`.

Amounts are strings with 4 decimals in the invoices' currency (`Decimal4`). Which fields a kind
needs (a date for an extension, an amount otherwise) is the service's 422, with its own codes.
"""

from __future__ import annotations

import uuid
from datetime import date, datetime
from enum import StrEnum
from typing import Annotated

from pydantic import BaseModel, Field, StringConstraints

from app.packs.base import RealisationRequestKind
from app.schemas.common import Decimal4, StrictModel
from app.schemas.money import Money, Reason


class RealisationRequestStatus(StrEnum):
    """draft -> sent -> approved | rejected; draft | sent -> withdrawn."""

    DRAFT = "draft"
    SENT = "sent"
    APPROVED = "approved"
    REJECTED = "rejected"
    WITHDRAWN = "withdrawn"


# A request in one of these blocks another of the same kind over the same invoice or record.
LIVE_REQUEST_STATUSES = frozenset({RealisationRequestStatus.DRAFT, RealisationRequestStatus.SENT})
# Allowed status changes.
REQUEST_TRANSITIONS: dict[RealisationRequestStatus, frozenset[RealisationRequestStatus]] = {
    RealisationRequestStatus.DRAFT: frozenset(
        {RealisationRequestStatus.SENT, RealisationRequestStatus.WITHDRAWN}
    ),
    RealisationRequestStatus.SENT: frozenset(
        {
            RealisationRequestStatus.APPROVED,
            RealisationRequestStatus.REJECTED,
            RealisationRequestStatus.WITHDRAWN,
        }
    ),
    RealisationRequestStatus.APPROVED: frozenset(),
    RealisationRequestStatus.REJECTED: frozenset(),
    RealisationRequestStatus.WITHDRAWN: frozenset(),
}

RequestReason = Annotated[
    str, StringConstraints(strip_whitespace=True, min_length=1, max_length=2000)
]
BankReference = Annotated[
    str, StringConstraints(strip_whitespace=True, min_length=1, max_length=64)
]


class RealisationRequestCreate(StrictModel):
    kind: RealisationRequestKind
    # The invoices whose proceeds the request is about: same currency, all open.
    invoice_ids: Annotated[list[uuid.UUID], Field(min_length=1, max_length=50)]
    # Realisation records of those invoices the request names (optional references).
    realisation_ids: Annotated[list[uuid.UUID], Field(default_factory=list, max_length=100)]
    reason: RequestReason
    # Extension only: the new deadline asked for.
    requested_date: date | None = None
    # Write-off / reduction only: in the invoices' currency.
    amount: Money | None = None


# --- #291 rrq letter (ADR 0375)
class RealisationRequestSend(StrictModel):
    """`POST /realisation-requests/{request_id}/send`: the bank and its contacts come from master
    data; the message is the optional covering note of the email."""

    bank_party_id: uuid.UUID
    contact_ids: Annotated[list[uuid.UUID], Field(min_length=1, max_length=10)]
    message: Annotated[str, StringConstraints(strip_whitespace=True, max_length=2000)] | None = None


# --- end #291 rrq letter


class RealisationRequestUpdate(StrictModel):
    """PATCH: only the fields sent change. A status change follows the request's transitions;
    `approved` needs a bank reference and records the effects."""

    status: RealisationRequestStatus | None = None
    reason: RequestReason | None = None
    requested_date: date | None = None
    amount: Money | None = None
    bank_reference: BankReference | None = None
    # Defaults to today when the request is approved or rejected.
    decided_on: date | None = None
    decision_note: Reason | None = None


class RequestWarningRead(BaseModel):
    """A pack limit the request is above (`above_pack_limit`) or couldn't be compared with
    (`limit_not_checked`). Advisory: the bank decides."""

    code: str
    message: str
    limit: str
    label: str
    measure: str
    limit_value: str
    unit: str
    actual: str | None
    invoice_ref: str | None
    sources: list[str]
    accessed_on: date | None
    verified: bool


class RequestInvoiceRead(BaseModel):
    invoice_id: uuid.UUID
    invoice_ref: str | None
    outstanding_at_request: Decimal4
    # The internal credit note an approved write-off or reduction booked on the invoice.
    credit_note_id: uuid.UUID | None
    credit_note_ref: str | None
    credited_amount: Decimal4 | None


class RealisationRequestRead(BaseModel):
    id: uuid.UUID
    ref: str
    kind: RealisationRequestKind
    kind_label: str
    status: RealisationRequestStatus
    status_label: str
    pack_code: str
    # The legal entity of its invoices (ADR 0130).
    entity_id: uuid.UUID
    # Who decides, from the pack's rule.
    authority: str | None
    invoice_ids: list[uuid.UUID]
    invoices: list[RequestInvoiceRead]
    realisation_ids: list[uuid.UUID]
    declaration_refs: list[str]
    reason: str
    requested_date: date | None
    extended_deadline: date | None
    amount: Decimal4 | None
    currency: str | None
    # What the invoices still owed when the request was raised.
    outstanding: Decimal4
    letter_document_id: uuid.UUID | None
    approval_id: uuid.UUID | None
    bank_reference: str | None
    decided_on: date | None
    decision_note: str | None
    warnings: list[RequestWarningRead]
    credit_note_ids: list[uuid.UUID]
    version: int
    created_at: datetime
    updated_at: datetime

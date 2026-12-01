"""Bank submissions, discrepancies, acceptance (ADR 0100; BNK-01…04, LC-03f)."""

from __future__ import annotations

import datetime as dt
import uuid
from datetime import date, datetime
from decimal import Decimal
from typing import Annotated, Literal

from pydantic import (
    BaseModel,
    BeforeValidator,
    ConfigDict,
    Field,
    StringConstraints,
    model_validator,
)

from app.core.bank_constants import BankRoute, BankSubmissionStatus, DiscrepancyResolution
from app.schemas.common import CurrencyCode, Decimal4, PositiveMoney, StrictModel, _no_float

Amount = Annotated[
    Decimal, BeforeValidator(_no_float), Field(gt=0, max_digits=18, decimal_places=4)
]
Ref64 = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=64)]
Note = Annotated[str, StringConstraints(strip_whitespace=True, max_length=4000)]
Reason = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=1000)]
Text = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=2000)]
TypeCode = Annotated[
    str,
    BeforeValidator(lambda v: v.strip().upper() if isinstance(v, str) else v),
    StringConstraints(pattern=r"^[A-Z][A-Z0-9_]{1,31}$"),
]


class SubmissionDocumentIn(StrictModel):
    document_id: uuid.UUID
    originals: Annotated[int, Field(ge=0, le=99)] | None = None
    copies: Annotated[int, Field(ge=0, le=99)] | None = None


class _Terms(StrictModel):
    bank_id: uuid.UUID | None = None
    credit_account_id: uuid.UUID | None = None
    counterparty_bank: Text | None = None
    drawee_id: uuid.UUID | None = None
    currency: CurrencyCode | None = None
    amount: Amount | None = None
    tenor_days: Annotated[int, Field(ge=0, le=3650)] | None = None
    tenor_text: Annotated[str, StringConstraints(strip_whitespace=True, max_length=120)] | None = (
        None
    )
    bank_reference: Ref64 | None = None
    notes: Note | None = None


class BankSubmissionCreate(_Terms):
    """A bill to lodge with a bank: under an LC (`lc_id`), D/P, D/A or direct."""

    route: BankRoute
    lc_id: uuid.UUID | None = None
    bank_id: uuid.UUID
    currency: CurrencyCode
    amount: Amount
    tenor_days: Annotated[int, Field(ge=0, le=3650)] = 0
    shipment_ids: Annotated[list[uuid.UUID], Field(min_length=1, max_length=50)]
    documents: Annotated[list[SubmissionDocumentIn], Field(max_length=100)] = Field(
        default_factory=list
    )

    @model_validator(mode="after")
    def _lc_route(self) -> BankSubmissionCreate:
        if (self.route is BankRoute.LC) != (self.lc_id is not None):
            raise ValueError("A bill under an LC names the LC; other routes don't.")
        if len(set(self.shipment_ids)) != len(self.shipment_ids):
            raise ValueError("Each shipment once.")
        return self


class BankSubmissionUpdate(_Terms):
    """Only the fields sent change. Drafts take every term; once submitted, only the bank's
    reference, the counterparty bank, notes and documents."""

    shipment_ids: Annotated[list[uuid.UUID], Field(min_length=1, max_length=50)] | None = None
    documents: Annotated[list[SubmissionDocumentIn], Field(max_length=100)] | None = None


class SubmissionTransitionIn(StrictModel):
    to: Literal[
        BankSubmissionStatus.SUBMITTED,
        BankSubmissionStatus.FORWARDED,
        BankSubmissionStatus.SETTLED,
        BankSubmissionStatus.REFUSED,
        BankSubmissionStatus.CANCELLED,
    ]
    # submitted: date lodged (required); forwarded: date sent on; settled: date paid (required).
    date: dt.date | None = None
    # submitted: the bank's reference for the bill (in India the FBN/FBC number).
    reference: Ref64 | None = None
    # settled: what was received, when it differs from the amount.
    amount: PositiveMoney | None = None
    reason: Reason | None = None


class AcceptanceIn(StrictModel):
    date: dt.date
    maturity: dt.date
    ref: Ref64 | None = None

    @model_validator(mode="after")
    def _maturity_after(self) -> AcceptanceIn:
        if self.maturity < self.date:
            raise ValueError("The maturity date can't be before the acceptance date.")
        return self


class DiscrepancyCreate(StrictModel):
    raised_on: date
    description: Text
    document_type_code: TypeCode | None = None
    fee_amount: PositiveMoney | None = None
    fee_currency: CurrencyCode | None = None

    @model_validator(mode="after")
    def _fee(self) -> DiscrepancyCreate:
        if (self.fee_amount is None) != (self.fee_currency is None):
            raise ValueError("A discrepancy fee needs its currency (and a currency its amount).")
        return self


class DiscrepancyUpdate(StrictModel):
    status: DiscrepancyResolution | None = None
    resolution_note: Note | None = None
    resolved_on: date | None = None
    description: Text | None = None
    fee_amount: PositiveMoney | None = None
    fee_currency: CurrencyCode | None = None


class DiscrepancyRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    raised_on: date
    description: str
    document_type_code: str | None
    status: DiscrepancyResolution
    resolution_note: str | None
    resolved_on: date | None
    fee_amount: Decimal4 | None
    fee_currency: str | None
    version: int
    created_by: uuid.UUID | None
    created_at: datetime
    updated_at: datetime


class SubmissionShipmentRead(BaseModel):
    shipment_id: uuid.UUID
    ref: str


class SubmissionDocumentRead(BaseModel):
    document_id: uuid.UUID
    file_name: str
    document_type_code: str
    originals: int | None
    copies: int | None


class SubmissionWarning(BaseModel):
    code: str
    message: str


class BankSubmissionRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    ref: str
    route: BankRoute
    lc_id: uuid.UUID | None
    lc_number: str | None = None
    bank_id: uuid.UUID
    bank_name: str | None = None
    credit_account_id: uuid.UUID | None
    credit_account_label: str | None = None
    counterparty_bank: str | None
    drawee_id: uuid.UUID | None
    drawee_name: str | None = None
    currency: str
    amount: Decimal4
    tenor_days: int
    tenor_text: str | None
    status: BankSubmissionStatus
    status_since: datetime
    status_reason: str | None
    submitted_on: date | None
    bank_reference: str | None
    forwarded_on: date | None
    acceptance_date: date | None
    maturity_date: date | None
    acceptance_ref: str | None
    settled_on: date | None
    settled_amount: Decimal4 | None
    notes: str | None
    shipments: list[SubmissionShipmentRead] = Field(default_factory=list)
    documents: list[SubmissionDocumentRead] = Field(default_factory=list)
    discrepancies: list[DiscrepancyRead] = Field(default_factory=list)
    open_discrepancies: int = 0
    # Accepted and past its maturity date without settlement.
    overdue: bool = False
    days_to_maturity: int | None = None
    # Never block: UCP 600 art. 6(e) expiry, art. 14(c) presentation period.
    warnings: list[SubmissionWarning] = Field(default_factory=list)
    transitions: list[BankSubmissionStatus] = Field(default_factory=list)
    version: int
    created_at: datetime
    updated_at: datetime

"""A bank payment advice email read into a suggested payment (ADR 0063). Never applied: a finance
person checks it and records it with `POST /payments` (source `advice_email`)."""

from __future__ import annotations

import uuid
from datetime import date
from typing import Literal

from pydantic import BaseModel

from app.schemas.common import Decimal4
from app.schemas.payments import PaymentCreate


class AdviceEvidenceRead(BaseModel):
    field: str
    quote: str
    # The quote occurs verbatim in the email (whitespace and case normalised).
    found: bool


class AdviceInvoiceCandidate(BaseModel):
    invoice_id: uuid.UUID
    ref: str
    currency: str
    outstanding_amount: Decimal4
    due_date: date
    matched_by: Literal["reference", "amount"]


class AdviceWarning(BaseModel):
    code: str
    message: str


class PaymentAdviceSuggestion(BaseModel):
    message_id: uuid.UUID
    thread_id: uuid.UUID
    is_payment_advice: bool
    # The body for `POST /payments`; None when the advice is incomplete or not an advice.
    payment: PaymentCreate | None
    # From the conversation's party in master data, never from the email.
    payer_party_id: uuid.UUID | None
    payer_name: str | None
    invoice_candidates: list[AdviceInvoiceCandidate]
    evidence: list[AdviceEvidenceRead]
    warnings: list[AdviceWarning]
    confidence: Decimal4 | None
    model: str | None
    prompt_version: str | None
    ai_run_id: uuid.UUID | None
    next_step: str

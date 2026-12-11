"""Bank statements as records (#258, ADR 0374): field names match the frontend.

Amounts are strings with 4 decimals. A statement shows its reconciliation counts; a line shows
its match."""

from __future__ import annotations

import uuid
from datetime import date, datetime

from pydantic import BaseModel

from app.core.bank_statement_constants import (
    LineDirection,
    LineMatchedType,
    LineMatchStatus,
    MatchReason,
    StatementStatus,
)
from app.schemas.common import Decimal4, StrictModel
from app.schemas.money import Reason


class BankStatementLineRead(BaseModel):
    id: uuid.UUID
    line_no: int
    direction: LineDirection
    amount: Decimal4
    currency: str
    value_date: date
    booking_date: date | None
    counterparty: str | None
    end_to_end_ref: str | None
    bank_ref: str | None
    remittance: str | None
    match_status: LineMatchStatus
    matched_type: LineMatchedType | None
    matched_id: uuid.UUID | None
    # The matched record's reference and, for a payment out, who was paid.
    matched_ref: str | None = None
    matched_payee: str | None = None
    ignore_reason: str | None
    matched_at: datetime | None
    matched_by: uuid.UUID | None


class BankStatementRead(BaseModel):
    id: uuid.UUID
    ref: str
    bank_account_id: uuid.UUID | None
    bank_account_label: str | None = None
    account_identifier: str | None
    format: str
    period_from: date | None
    period_to: date | None
    opening_balance: Decimal4 | None
    closing_balance: Decimal4 | None
    currency: str
    document_id: uuid.UUID | None
    line_count: int
    credit_count: int
    debit_count: int
    matched_count: int
    ignored_count: int
    unmatched_count: int
    status: StatementStatus
    status_label: str
    created_at: datetime
    created_by: uuid.UUID | None
    version: int


class BankStatementDetail(BankStatementRead):
    """A statement with its lines (the first 500; `next_line_cursor` pages the rest)."""

    lines: list[BankStatementLineRead]
    next_line_cursor: str | None = None


class MatchSuggestion(BaseModel):
    matched_type: LineMatchedType
    matched_id: uuid.UUID
    ref: str
    payee: str | None
    amount: Decimal4
    currency: str
    bank_charges: Decimal4 | None
    payment_date: date
    score: float
    reasons: list[MatchReason]


class MatchSuggestionList(BaseModel):
    items: list[MatchSuggestion]


class LineMatch(StrictModel):
    matched_type: LineMatchedType
    matched_id: uuid.UUID


class LineIgnore(StrictModel):
    reason: Reason


class LineUnmatch(StrictModel):
    reason: Reason


class LineActionResult(BaseModel):
    """What a match, ignore or unmatch changed: the line and its statement (new status, counts and
    version for the next `If-Match`)."""

    line: BankStatementLineRead
    statement: BankStatementRead

"""Bank statements as records (#258, ADR 0374): value sets mirroring the CHECK constraints of
migration 0462 (ADR 0006: no Postgres enums)."""

from __future__ import annotations

from datetime import timedelta
from enum import StrEnum
from typing import Final

SUBJECT: Final = "bank_statement"
SERIES: Final = "bank_statement"
DOCUMENT_TYPE: Final = "BANK_STATEMENT"
# A debit is suggested against payments dated within this many days of its value date.
DATE_WINDOW: Final = timedelta(days=5)
# `GET /bank-statements/{id}` returns this many lines at most (paginated beyond it).
MAX_INLINE_LINES: Final = 500


class StatementStatus(StrEnum):
    OPEN = "open"
    RECONCILED = "reconciled"
    UNRESOLVED_ACCOUNT = "unresolved_account"


class LineDirection(StrEnum):
    CREDIT = "credit"
    DEBIT = "debit"


class LineMatchStatus(StrEnum):
    UNMATCHED = "unmatched"
    MATCHED = "matched"
    IGNORED = "ignored"


class LineMatchedType(StrEnum):
    PAYMENT = "payment"
    OUTGOING_PAYMENT = "outgoing_payment"


class MatchReason(StrEnum):
    AMOUNT_EXACT = "amount_exact"
    AMOUNT_WITH_CHARGES = "amount_with_charges"
    AMOUNT_CONVERTED = "amount_converted"
    DATE_WITHIN_5_DAYS = "date_within_5_days"
    BANK_REF_IN_REMITTANCE = "bank_ref_in_remittance"

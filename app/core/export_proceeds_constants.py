"""Export proceeds countdown per shipping bill (#865, RLS-01): bands, step statuses, due-date
basis and next actions. Strings in the API, never Postgres enums (ADR 0006)."""

from __future__ import annotations

from enum import StrEnum
from typing import Final


class ProceedsBand(StrEnum):
    OK = "ok"
    DUE_SOON = "due_soon"
    OVERDUE = "overdue"
    # Overdue past the pack's caution-list number of days.
    CAUTION = "caution"
    NO_DUE_DATE = "no_due_date"


class ProceedsStepStatus(StrEnum):
    DONE = "done"
    PARTIAL = "partial"
    MISSING = "missing"
    # The step can't start before an earlier one.
    NOT_YET = "not_yet"


class DueDateBasis(StrEnum):
    EXTENSION = "extension"
    REALISATION_RECORD = "realisation_record"
    INVOICE_DATE = "invoice_date"


class NextAction(StrEnum):
    ADD_INVOICE = "add_invoice"
    COLLECT_PAYMENT = "collect_payment"
    GET_BANK_ADVICE = "get_bank_advice"
    COMPLETE_STAGE = "complete_stage"
    REQUEST_EXTENSION = "request_extension"
    NONE = "none"


# Upper bound on candidate shipping bills read per list call (oldest first; `truncated` beyond).
EXPORT_PROCEEDS_SCAN: Final = 2000
# The starting value of a drafted extension's new date (the person edits it; not a rule).
DRAFT_EXTENSION_DAYS: Final = 90


# --- #884 bank confirmation
class BankProceedsStatus(StrEnum):
    """The bank's own view of a shipping bill, recorded by a person (IN: EDPMS at the AD bank)."""

    OPEN = "open"
    CLOSED = "closed"


BANK_CONFIRMED: Final = "export_proceeds.bank_confirmed"
BANK_CONFIRMATION_SUBJECT: Final = "proceeds_bank_confirmation"
# --- end #884


# --- #885 caution alert
class CautionRiskReason(StrEnum):
    """Which of the pack's limits a shipping bill is near or past."""

    CAUTION_LIST = "caution_list"
    RESTRICTION = "restriction"


# --- end #885

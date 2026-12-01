"""Value sets for letters of credit (scrutiny, links) and bank submissions (phase C4, ADRs 0099,
0100). Pure data; every value set here is mirrored by a CHECK constraint in migration 0054."""

from __future__ import annotations

from enum import StrEnum
from typing import Final


class ScrutinyDecision(StrEnum):
    OK = "ok"
    AMEND = "amend"  # ask the buyer for an amendment (LC-04)
    ACCEPT_RISK = "accept_risk"


class LCLinkType(StrEnum):
    SALES_ORDER = "sales_order"
    SHIPMENT = "shipment"


class BankRoute(StrEnum):
    LC = "lc"  # documents under a letter of credit
    DP = "dp"  # documents against payment (collection)
    DA = "da"  # documents against acceptance (collection)
    DIRECT = "direct"  # documents sent straight to the buyer; proceeds through the bank


class BankSubmissionStatus(StrEnum):
    DRAFT = "draft"
    SUBMITTED = "submitted"  # lodged with our bank (its reference: FBN/FBC in India)
    FORWARDED = "forwarded"  # our bank sent the documents to the issuing/collecting bank
    ACCEPTED = "accepted"  # a usance bill accepted: maturity known
    SETTLED = "settled"  # proceeds received
    REFUSED = "refused"  # refused or unpaid
    CANCELLED = "cancelled"


TERMINAL_SUBMISSION_STATUSES: Final = frozenset(
    {BankSubmissionStatus.SETTLED, BankSubmissionStatus.REFUSED, BankSubmissionStatus.CANCELLED}
)
# Drawings under an LC: what counts against its balance.
DRAWN_STATUSES: Final = frozenset(
    {
        BankSubmissionStatus.SUBMITTED,
        BankSubmissionStatus.FORWARDED,
        BankSubmissionStatus.ACCEPTED,
        BankSubmissionStatus.SETTLED,
    }
)
# Not finished yet: blocks closing the LC.
OPEN_DRAWING_STATUSES: Final = frozenset(
    {
        BankSubmissionStatus.SUBMITTED,
        BankSubmissionStatus.FORWARDED,
        BankSubmissionStatus.ACCEPTED,
    }
)
# Any drawing that isn't cancelled or refused: blocks cancelling the LC.
LIVE_SUBMISSION_STATUSES: Final = frozenset(
    {BankSubmissionStatus.DRAFT} | OPEN_DRAWING_STATUSES | {BankSubmissionStatus.SETTLED}
)
# The documents left our hands (the documents track's `released` fact, ADR 0101).
LODGED_STATUSES: Final = frozenset(
    {
        BankSubmissionStatus.SUBMITTED,
        BankSubmissionStatus.FORWARDED,
        BankSubmissionStatus.ACCEPTED,
        BankSubmissionStatus.SETTLED,
        BankSubmissionStatus.REFUSED,
    }
)


class DiscrepancyResolution(StrEnum):
    OPEN = "open"
    WAIVER_SOUGHT = "waiver_sought"  # the bank asked the applicant to waive it (UCP 600 16(b))
    CORRECTED = "corrected"
    WAIVED = "waived"
    REFUSED = "refused"


OPEN_DISCREPANCY_STATUSES: Final = frozenset(
    {DiscrepancyResolution.OPEN, DiscrepancyResolution.WAIVER_SOUGHT}
)

BANK_MATURITY_TIMER: Final = "bank_submission.maturity"
BANK_SUBMISSION_SERIES: Final = "bank_submission"

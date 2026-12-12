"""Claims (ADR 0378, CLM-01/02): kinds, directions, the status workflow, root causes, the claim's
own timeline and the time-bar reminders.

A claim is `received` (a buyer claims against us) or `filed` (we claim from an insurer, a carrier
or a supplier). Its status moves through `POST /claims/{id}/transitions` along `CLAIM_TRANSITIONS`;
`settled` is set only by the settlement work, never by a transition.
"""

from __future__ import annotations

from datetime import date
from enum import StrEnum
from typing import Final


class ClaimKind(StrEnum):
    QUALITY = "quality"
    QUANTITY = "quantity"
    TRANSIT_DAMAGE = "transit_damage"
    CREDIT_INSURANCE = "credit_insurance"
    OTHER = "other"


class ClaimDirection(StrEnum):
    """`received`: a buyer claims against us. `filed`: we claim from someone else."""

    RECEIVED = "received"
    FILED = "filed"


class CounterpartyRole(StrEnum):
    BUYER = "buyer"
    INSURER = "insurer"
    CARRIER = "carrier"
    SUPPLIER = "supplier"
    OTHER = "other"


class ClaimStatus(StrEnum):
    DRAFT = "draft"
    LODGED = "lodged"
    SURVEYING = "surveying"
    NEGOTIATING = "negotiating"
    AGREED = "agreed"
    SETTLED = "settled"
    REJECTED = "rejected"
    WITHDRAWN = "withdrawn"


class RootCause(StrEnum):
    PACKING = "packing"
    PRODUCTION = "production"
    RAW_MATERIAL = "raw_material"
    HANDLING_IN_TRANSIT = "handling_in_transit"
    CARRIER = "carrier"
    DOCUMENTATION = "documentation"
    BUYER_SIDE = "buyer_side"
    WEATHER = "weather"
    INSOLVENCY = "insolvency"
    PROTRACTED_DEFAULT = "protracted_default"
    UNKNOWN = "unknown"


class ClaimEventKind(StrEnum):
    """What a line of the claim's own timeline records (frontend `ClaimEvent.kind`)."""

    CREATED = "created"
    STATUS = "status"
    SURVEY = "survey"
    EVIDENCE = "evidence"
    SETTLEMENT = "settlement"
    RECOVERY = "recovery"
    EDIT = "edit"


class ClaimGroupBy(StrEnum):
    STATUS = "status"
    KIND = "kind"
    DIRECTION = "direction"


class ClaimDeadline(StrEnum):
    """The hard deadlines a claim can carry; `time_bar` is the nearest open one."""

    NOTICE = "notice_due_on"
    SUIT = "suit_due_on"
    DUE = "due_date"


# Credit insurance and transit damage are claims we file (422 `claim_direction` otherwise).
FILED_ONLY_KINDS: Final = frozenset({ClaimKind.TRANSIT_DAMAGE, ClaimKind.CREDIT_INSURANCE})

# Done with: no edits (409 `claim_closed`), no deadlines.
CLOSED_CLAIM_STATUSES: Final = frozenset(
    {ClaimStatus.SETTLED, ClaimStatus.REJECTED, ClaimStatus.WITHDRAWN}
)
OPEN_CLAIM_STATUSES: Final = frozenset(ClaimStatus) - CLOSED_CLAIM_STATUSES

# Moves by `POST /claims/{id}/transitions` (ADR 0378 §2). `rejected` and `withdrawn` are reachable
# from every open status and need a reason; a rejected claim we filed can be reopened (back to
# `negotiating`, with a reason). `settled` is never a transition target (422 `use_settlement`).
CLAIM_TRANSITIONS: Final[dict[ClaimStatus, frozenset[ClaimStatus]]] = {
    ClaimStatus.DRAFT: frozenset({ClaimStatus.LODGED}),
    ClaimStatus.LODGED: frozenset({ClaimStatus.SURVEYING, ClaimStatus.NEGOTIATING}),
    ClaimStatus.SURVEYING: frozenset({ClaimStatus.NEGOTIATING}),
    ClaimStatus.NEGOTIATING: frozenset({ClaimStatus.SURVEYING, ClaimStatus.AGREED}),
    ClaimStatus.AGREED: frozenset({ClaimStatus.NEGOTIATING}),
    ClaimStatus.SETTLED: frozenset(),
    ClaimStatus.REJECTED: frozenset({ClaimStatus.NEGOTIATING}),
    ClaimStatus.WITHDRAWN: frozenset(),
}
for _open in OPEN_CLAIM_STATUSES:
    CLAIM_TRANSITIONS[_open] = CLAIM_TRANSITIONS[_open] | {
        ClaimStatus.REJECTED,
        ClaimStatus.WITHDRAWN,
    }

# The shortest reason a person gives for rejecting, withdrawing or reopening (as the screens ask).
REASON_MIN: Final = 10
REASON_MAX: Final = 500

# Archive is for drafts and claims that ended without money (409 `claim_in_use` otherwise: a
# settled claim stays on record, one in progress is withdrawn first).
ARCHIVABLE_STATUSES: Final = frozenset(
    {ClaimStatus.DRAFT, ClaimStatus.REJECTED, ClaimStatus.WITHDRAWN}
)

# Board columns in workflow order.
GROUP_ORDER: Final[dict[ClaimGroupBy, tuple[str, ...]]] = {
    ClaimGroupBy.STATUS: tuple(ClaimStatus),
    ClaimGroupBy.KIND: tuple(ClaimKind),
    ClaimGroupBy.DIRECTION: tuple(ClaimDirection),
}
# Claims listed per board column (counts and totals always cover every claim).
BOARD_ITEMS_DEFAULT: Final = 50

# Notice to the counterparty within N days of discovery: N from the linked marine policy, else
# this default. Never a legal time limit. The ticket names a workspace setting
# `claims.notice_days`; no workspace settings store exists for claims yet, so the default is a
# constant until a follow-up adds the setting (ADR 0378 §3).
DEFAULT_NOTICE_DAYS: Final = 30
# The owner is reminded this many days before the time bar, once each.
REMINDER_DAYS: Final = (7, 1)

CLAIM_SUBJECT: Final = "claim"
CLAIM_SERIES: Final = "claim"
CLAIM_TIME_BAR_TIMER: Final = "claim.time_bar"


def time_bar_timer_key(claim_id: object, days: int, time_bar: date) -> str:
    """`claim:<id>:<kind>`, the kind naming the reminder and the deadline it is for, so a reminder
    fires once per deadline date and a moved deadline arms fresh ones."""
    return f"{CLAIM_SUBJECT}:{claim_id}:time_bar_{days}d:{time_bar.isoformat()}"


# --- #322 claim evidence
class ClaimEvidenceKind(StrEnum):
    """What a file attached to a claim is (frontend `ClaimEvidence.kind`)."""

    PHOTO = "photo"
    SURVEY_REPORT = "survey_report"
    LAB_REPORT = "lab_report"
    INVOICE = "invoice"
    PACKING_LIST = "packing_list"
    BILL_OF_LADING = "bill_of_lading"
    DELIVERY_RECEIPT = "delivery_receipt"
    CORRESPONDENCE = "correspondence"
    CREDIT_NOTE = "credit_note"
    OTHER = "other"


EVIDENCE_NOTE_MAX: Final = 500
# --- end #322

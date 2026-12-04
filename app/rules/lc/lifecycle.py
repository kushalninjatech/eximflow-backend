"""An LC's status machine (ADR 0099). Pure: the caller passes the drawings it found and today.

```
review   draft_received · received · under_review · amendment_requested · accepted · utilized
end      closed · cancelled · expired          (expired → closed is still allowed)
```

Review states move freely among themselves (back to `draft_received` excepted). Cancelling needs a
reason and no live drawing; closing needs no open drawing (submitted, forwarded, accepted);
`expired` only after the expiry date.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date

from app.core.rules_constants import (
    LC_APPLICANT_ONLY_STATUSES,
    LC_BENEFICIARY_ONLY_STATUSES,
    LC_ENDED_STATUSES,
    LCRole,
    LCStatus,
)

REVIEW_STATUSES = frozenset(LCStatus) - LC_ENDED_STATUSES


@dataclass(frozen=True)
class LCDrawingCounts:
    live: int = 0  # any drawing not cancelled or refused (drafts too)
    open: int = 0  # submitted, forwarded or accepted


class LCTransitionError(Exception):
    """`code`: illegal_transition | reason_required | has_drawings | open_drawings | not_expired
    | issue_details_required (an applicant LC issued without its number and issue date)."""

    def __init__(self, code: str) -> None:
        super().__init__(code)
        self.code = code


def check_transition(
    current: LCStatus,
    to: LCStatus,
    *,
    reason: str | None,
    expiry_date: date,
    today: date,
    drawings: LCDrawingCounts,
    role: LCRole = LCRole.BENEFICIARY,
    lc_number: str | None = None,
    issue_date: date | None = None,
) -> None:
    """Raise `LCTransitionError` when the move can't happen. `role` picks the machine (ADR 0397):
    a beneficiary LC never enters the applicant statuses; `lc_number`/`issue_date` matter only to
    an applicant LC being issued."""
    if role is LCRole.APPLICANT:
        _check_applicant(current, to, lc_number=lc_number, issue_date=issue_date)
    elif to in LC_APPLICANT_ONLY_STATUSES:
        raise LCTransitionError("illegal_transition")
    if to == current:
        raise LCTransitionError("illegal_transition")
    if current in (LCStatus.CLOSED, LCStatus.CANCELLED):
        raise LCTransitionError("illegal_transition")
    if current is LCStatus.EXPIRED and to is not LCStatus.CLOSED:
        raise LCTransitionError("illegal_transition")
    if to is LCStatus.DRAFT_RECEIVED:
        raise LCTransitionError("illegal_transition")
    match to:
        case LCStatus.CANCELLED:
            if not (reason or "").strip():
                raise LCTransitionError("reason_required")
            if drawings.live > 0:
                raise LCTransitionError("has_drawings")
        case LCStatus.CLOSED:
            if drawings.open > 0:
                raise LCTransitionError("open_drawings")
        case LCStatus.EXPIRED:
            if today <= expiry_date:
                raise LCTransitionError("not_expired")
        case _:
            pass


def allowed_targets(
    current: LCStatus,
    *,
    expiry_date: date,
    today: date,
    drawings: LCDrawingCounts,
    role: LCRole = LCRole.BENEFICIARY,
    lc_number: str | None = None,
    issue_date: date | None = None,
) -> list[LCStatus]:
    """Moves the LC page can offer now (a reason is assumed where one is needed)."""
    out: list[LCStatus] = []
    for to in LCStatus:
        try:
            check_transition(
                current,
                to,
                reason="x",
                expiry_date=expiry_date,
                today=today,
                drawings=drawings,
                role=role,
                lc_number=lc_number,
                issue_date=issue_date,
            )
        except LCTransitionError:
            continue
        out.append(to)
    return out


# --- #349 import lc: the applicant machine (ADR 0397 §3)
#
# application_draft ──(approval)──▶ applied ──(lc_number + issue_date)──▶ issued
#         ▲                            │
#         └──── returned by the bank ──┘
# issued · amendment_requested · utilized move freely among themselves; the end states and their
# rules (reason, drawings, expiry) are the shared ones above. An application is cancelled, never
# closed or expired.

APPLICANT_ACTIVE_STATUSES = frozenset(
    {LCStatus.ISSUED, LCStatus.AMENDMENT_REQUESTED, LCStatus.UTILIZED}
)


def _check_applicant(
    current: LCStatus, to: LCStatus, *, lc_number: str | None, issue_date: date | None
) -> None:
    if to in LC_BENEFICIARY_ONLY_STATUSES or current in LC_BENEFICIARY_ONLY_STATUSES:
        raise LCTransitionError("illegal_transition")
    allowed_from: frozenset[LCStatus]
    match to:
        case LCStatus.APPLICATION_DRAFT:
            allowed_from = frozenset({LCStatus.APPLIED})
        case LCStatus.APPLIED:
            allowed_from = frozenset({LCStatus.APPLICATION_DRAFT})
        case LCStatus.ISSUED:
            allowed_from = frozenset(
                {LCStatus.APPLIED, LCStatus.AMENDMENT_REQUESTED, LCStatus.UTILIZED}
            )
        case LCStatus.AMENDMENT_REQUESTED | LCStatus.UTILIZED | LCStatus.EXPIRED:
            allowed_from = APPLICANT_ACTIVE_STATUSES
        case LCStatus.CLOSED:
            allowed_from = APPLICANT_ACTIVE_STATUSES | {LCStatus.EXPIRED}
        case _:  # cancelled: from anything not ended (the shared rules check the rest)
            allowed_from = frozenset(LCStatus) - LC_ENDED_STATUSES
    if current not in allowed_from or current == to:
        raise LCTransitionError("illegal_transition")
    missing_details = not (lc_number or "").strip() or issue_date is None
    if current is LCStatus.APPLIED and to is LCStatus.ISSUED and missing_details:
        raise LCTransitionError("issue_details_required")


# --- end #349

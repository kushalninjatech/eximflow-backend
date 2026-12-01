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

from app.core.rules_constants import LC_ENDED_STATUSES, LCStatus

REVIEW_STATUSES = frozenset(LCStatus) - LC_ENDED_STATUSES


@dataclass(frozen=True)
class LCDrawingCounts:
    live: int = 0  # any drawing not cancelled or refused (drafts too)
    open: int = 0  # submitted, forwarded or accepted


class LCTransitionError(Exception):
    """`code`: illegal_transition | reason_required | has_drawings | open_drawings | not_expired."""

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
) -> None:
    """Raise `LCTransitionError` when the move can't happen."""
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
    current: LCStatus, *, expiry_date: date, today: date, drawings: LCDrawingCounts
) -> list[LCStatus]:
    """Moves the LC page can offer now (a reason is assumed where one is needed)."""
    out: list[LCStatus] = []
    for to in LCStatus:
        try:
            check_transition(
                current, to, reason="x", expiry_date=expiry_date, today=today, drawings=drawings
            )
        except LCTransitionError:
            continue
        out.append(to)
    return out

"""A bank submission's status machine (ADR 0100 §2). Pure: no I/O.

```
draft → submitted → forwarded → accepted → settled
          submitted | forwarded → settled          (sight bills)
          submitted | forwarded | accepted → refused   (a reason)
draft | submitted → cancelled                          (a reason)
```

`accepted` is reached only through the acceptance endpoint (date, maturity, reference).
"""

from __future__ import annotations

from app.core.bank_constants import BankRoute, BankSubmissionStatus

S = BankSubmissionStatus

MOVES: dict[BankSubmissionStatus, frozenset[BankSubmissionStatus]] = {
    S.DRAFT: frozenset({S.SUBMITTED, S.CANCELLED}),
    S.SUBMITTED: frozenset({S.FORWARDED, S.SETTLED, S.REFUSED, S.CANCELLED}),
    S.FORWARDED: frozenset({S.SETTLED, S.REFUSED}),
    S.ACCEPTED: frozenset({S.SETTLED, S.REFUSED}),
    S.SETTLED: frozenset(),
    S.REFUSED: frozenset(),
    S.CANCELLED: frozenset(),
}
NEEDS_REASON = frozenset({S.REFUSED, S.CANCELLED})
NEEDS_DATE = frozenset({S.SUBMITTED, S.SETTLED})
ACCEPTABLE_FROM = frozenset({S.SUBMITTED, S.FORWARDED})


class SubmissionTransitionError(Exception):
    """`code`: illegal_transition | use_acceptance | reason_required | date_required."""

    def __init__(self, code: str) -> None:
        super().__init__(code)
        self.code = code


def check_move(
    current: BankSubmissionStatus,
    to: BankSubmissionStatus,
    *,
    reason: str | None,
    has_date: bool,
) -> None:
    if to is S.ACCEPTED:
        raise SubmissionTransitionError("use_acceptance")
    if to not in MOVES[current]:
        raise SubmissionTransitionError("illegal_transition")
    if to in NEEDS_REASON and not (reason or "").strip():
        raise SubmissionTransitionError("reason_required")
    if to in NEEDS_DATE and not has_date:
        raise SubmissionTransitionError("date_required")


def is_usance(route: BankRoute, tenor_days: int) -> bool:
    """Bills that are accepted before they are paid: D/A, or a tenor after sight."""
    return route is BankRoute.DA or tenor_days > 0


def can_accept(current: BankSubmissionStatus, route: BankRoute, tenor_days: int) -> bool:
    return current in ACCEPTABLE_FROM and is_usance(route, tenor_days)


def allowed(
    current: BankSubmissionStatus, route: BankRoute, tenor_days: int
) -> list[BankSubmissionStatus]:
    """Moves the page can offer (acceptance included when it applies)."""
    out = sorted(MOVES[current], key=list(S).index)
    if can_accept(current, route, tenor_days):
        out.append(S.ACCEPTED)
    return sorted(out, key=list(S).index)

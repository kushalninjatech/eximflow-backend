"""The applicant LC machine (ADR 0397 §3), and the beneficiary machine left as it was."""

from __future__ import annotations

from datetime import date

import pytest

from app.core.rules_constants import (
    LC_APPLICANT_ONLY_STATUSES,
    LC_BENEFICIARY_ONLY_STATUSES,
    LCRole,
    LCStatus,
)
from app.rules.lc.lifecycle import (
    LCDrawingCounts,
    LCTransitionError,
    allowed_targets,
    check_transition,
)

TODAY = date(2026, 12, 4)
EXPIRY = date(2027, 3, 31)
NONE = LCDrawingCounts()
S = LCStatus
A = LCRole.APPLICANT


def _check(
    current: LCStatus,
    to: LCStatus,
    *,
    role: LCRole = A,
    reason: str | None = "Synthetic reason",
    today: date = TODAY,
    drawings: LCDrawingCounts = NONE,
    lc_number: str | None = "SYN-ILC-0001",
    issue_date: date | None = TODAY,
) -> None:
    check_transition(
        current,
        to,
        reason=reason,
        expiry_date=EXPIRY,
        today=today,
        drawings=drawings,
        role=role,
        lc_number=lc_number,
        issue_date=issue_date,
    )


def _code(current: LCStatus, to: LCStatus, **kw: object) -> str:
    with pytest.raises(LCTransitionError) as exc:
        _check(current, to, **kw)  # type: ignore[arg-type]
    return exc.value.code


@pytest.mark.parametrize(
    ("current", "to"),
    [
        (S.APPLICATION_DRAFT, S.APPLIED),
        (S.APPLIED, S.APPLICATION_DRAFT),
        (S.APPLIED, S.ISSUED),
        (S.ISSUED, S.AMENDMENT_REQUESTED),
        (S.AMENDMENT_REQUESTED, S.ISSUED),
        (S.ISSUED, S.UTILIZED),
        (S.UTILIZED, S.ISSUED),
        (S.AMENDMENT_REQUESTED, S.UTILIZED),
        (S.ISSUED, S.CLOSED),
        (S.UTILIZED, S.CLOSED),
        (S.APPLICATION_DRAFT, S.CANCELLED),
        (S.APPLIED, S.CANCELLED),
        (S.ISSUED, S.CANCELLED),
        (S.EXPIRED, S.CLOSED),
    ],
)
def test_applicant_allowed_moves(current: LCStatus, to: LCStatus) -> None:
    _check(current, to)


@pytest.mark.parametrize(
    ("current", "to"),
    [
        (S.APPLICATION_DRAFT, S.ACCEPTED),
        (S.APPLICATION_DRAFT, S.RECEIVED),
        (S.APPLICATION_DRAFT, S.UNDER_REVIEW),
        (S.APPLICATION_DRAFT, S.DRAFT_RECEIVED),
        (S.APPLICATION_DRAFT, S.ISSUED),
        (S.APPLICATION_DRAFT, S.UTILIZED),
        (S.APPLICATION_DRAFT, S.AMENDMENT_REQUESTED),
        (S.APPLICATION_DRAFT, S.CLOSED),
        (S.APPLICATION_DRAFT, S.EXPIRED),
        (S.APPLICATION_DRAFT, S.APPLICATION_DRAFT),
        (S.APPLIED, S.APPLIED),
        (S.APPLIED, S.UTILIZED),
        (S.APPLIED, S.CLOSED),
        (S.ISSUED, S.APPLIED),
        (S.ISSUED, S.APPLICATION_DRAFT),
        (S.ISSUED, S.ISSUED),
        (S.ISSUED, S.ACCEPTED),
        (S.CLOSED, S.ISSUED),
        (S.CANCELLED, S.APPLICATION_DRAFT),
        (S.EXPIRED, S.ISSUED),
        # A row in a beneficiary status can't be moved by the applicant machine.
        (S.ACCEPTED, S.ISSUED),
    ],
)
def test_applicant_illegal_pairs(current: LCStatus, to: LCStatus) -> None:
    assert _code(current, to) == "illegal_transition"


@pytest.mark.parametrize(
    "kwargs",
    [{"lc_number": None}, {"lc_number": "  "}, {"issue_date": None}],
)
def test_issuing_needs_the_number_and_issue_date(kwargs: dict[str, object]) -> None:
    assert _code(S.APPLIED, S.ISSUED, **kwargs) == "issue_details_required"


def test_shared_end_rules_apply_to_applicant_lcs() -> None:
    assert _code(S.APPLICATION_DRAFT, S.CANCELLED, reason=" ") == "reason_required"
    assert _code(S.ISSUED, S.CANCELLED, drawings=LCDrawingCounts(live=1, open=1)) == "has_drawings"
    assert _code(S.ISSUED, S.CLOSED, drawings=LCDrawingCounts(live=1, open=1)) == "open_drawings"
    assert _code(S.ISSUED, S.EXPIRED) == "not_expired"
    _check(S.ISSUED, S.EXPIRED, today=date(2027, 4, 1))


@pytest.mark.parametrize("to", sorted(LC_APPLICANT_ONLY_STATUSES))
@pytest.mark.parametrize("current", sorted(LCStatus))
def test_beneficiary_lcs_never_enter_applicant_statuses(current: LCStatus, to: LCStatus) -> None:
    with pytest.raises(LCTransitionError) as exc:
        check_transition(current, to, reason="x", expiry_date=EXPIRY, today=TODAY, drawings=NONE)
    assert exc.value.code == "illegal_transition"


def test_beneficiary_targets_are_what_they_were() -> None:
    """The default role keeps ADR 0099's machine: the same targets as before the new statuses."""
    old = [s for s in LCStatus if s not in LC_APPLICANT_ONLY_STATUSES]
    for current in old:
        targets = allowed_targets(current, expiry_date=EXPIRY, today=TODAY, drawings=NONE)
        assert not set(targets) & LC_APPLICANT_ONLY_STATUSES
    received = allowed_targets(S.RECEIVED, expiry_date=EXPIRY, today=TODAY, drawings=NONE)
    assert set(received) == {
        S.UNDER_REVIEW,
        S.AMENDMENT_REQUESTED,
        S.ACCEPTED,
        S.UTILIZED,
        S.CLOSED,
        S.CANCELLED,
    }


def test_applicant_targets() -> None:
    def targets(current: LCStatus, **kw: object) -> set[LCStatus]:
        return set(
            allowed_targets(
                current,
                expiry_date=EXPIRY,
                today=TODAY,
                drawings=NONE,
                role=A,
                **kw,  # type: ignore[arg-type]
            )
        )

    assert targets(S.APPLICATION_DRAFT) == {S.APPLIED, S.CANCELLED}
    assert targets(S.APPLIED) == {S.APPLICATION_DRAFT, S.CANCELLED}
    assert targets(S.APPLIED, lc_number="SYN-ILC-1", issue_date=TODAY) == {
        S.APPLICATION_DRAFT,
        S.ISSUED,
        S.CANCELLED,
    }
    assert targets(S.ISSUED) == {S.AMENDMENT_REQUESTED, S.UTILIZED, S.CLOSED, S.CANCELLED}
    assert targets(S.EXPIRED) == {S.CLOSED}
    assert targets(S.CLOSED) == set()
    assert not targets(S.ISSUED) & LC_BENEFICIARY_ONLY_STATUSES

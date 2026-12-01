"""Bank submission status machine and maturity timing (ADR 0100), pure."""

from __future__ import annotations

import uuid
from datetime import UTC, date, datetime

import pytest

from app.core.bank_constants import BankRoute, BankSubmissionStatus
from app.services import bank_submission_states as states
from app.services.bank_submission_service import maturity_due, maturity_key

S = BankSubmissionStatus


@pytest.mark.parametrize(
    ("current", "to", "kwargs"),
    [
        (S.DRAFT, S.SUBMITTED, {"has_date": True}),
        (S.DRAFT, S.CANCELLED, {"reason": "x"}),
        (S.SUBMITTED, S.FORWARDED, {}),
        (S.SUBMITTED, S.SETTLED, {"has_date": True}),
        (S.FORWARDED, S.REFUSED, {"reason": "unpaid"}),
        (S.ACCEPTED, S.SETTLED, {"has_date": True}),
        (S.SUBMITTED, S.CANCELLED, {"reason": "withdrawn"}),
    ],
)
def test_allowed_moves(
    current: BankSubmissionStatus, to: BankSubmissionStatus, kwargs: dict[str, object]
) -> None:
    states.check_move(
        current,
        to,
        reason=kwargs.get("reason"),  # type: ignore[arg-type]
        has_date=bool(kwargs.get("has_date", False)),
    )


@pytest.mark.parametrize(
    ("current", "to", "reason", "has_date", "code"),
    [
        (S.DRAFT, S.ACCEPTED, None, True, "use_acceptance"),
        (S.DRAFT, S.FORWARDED, None, True, "illegal_transition"),
        (S.FORWARDED, S.CANCELLED, "x", True, "illegal_transition"),
        (S.SETTLED, S.REFUSED, "x", True, "illegal_transition"),
        (S.CANCELLED, S.SUBMITTED, None, True, "illegal_transition"),
        (S.SUBMITTED, S.REFUSED, " ", True, "reason_required"),
        (S.DRAFT, S.SUBMITTED, None, False, "date_required"),
        (S.FORWARDED, S.SETTLED, None, False, "date_required"),
    ],
)
def test_refused_moves(
    current: BankSubmissionStatus,
    to: BankSubmissionStatus,
    reason: str | None,
    has_date: bool,
    code: str,
) -> None:
    with pytest.raises(states.SubmissionTransitionError) as exc:
        states.check_move(current, to, reason=reason, has_date=has_date)
    assert exc.value.code == code


@pytest.mark.parametrize(
    ("route", "tenor", "usance"),
    [
        (BankRoute.DA, 0, True),
        (BankRoute.DP, 30, True),
        (BankRoute.LC, 90, True),
        (BankRoute.LC, 0, False),
        (BankRoute.DP, 0, False),
        (BankRoute.DIRECT, 0, False),
    ],
)
def test_usance_bills_are_accepted(route: BankRoute, tenor: int, usance: bool) -> None:
    assert states.is_usance(route, tenor) is usance
    assert states.can_accept(S.SUBMITTED, route, tenor) is usance
    assert states.can_accept(S.FORWARDED, route, tenor) is usance
    assert not states.can_accept(S.DRAFT, route, tenor)
    assert not states.can_accept(S.ACCEPTED, route, tenor)


def test_allowed_lists_acceptance_only_where_it_applies() -> None:
    assert states.allowed(S.DRAFT, BankRoute.DA, 60) == [S.SUBMITTED, S.CANCELLED]
    assert states.allowed(S.SUBMITTED, BankRoute.DA, 60) == [
        S.FORWARDED,
        S.ACCEPTED,
        S.SETTLED,
        S.REFUSED,
        S.CANCELLED,
    ]
    assert S.ACCEPTED not in states.allowed(S.SUBMITTED, BankRoute.DP, 0)
    assert states.allowed(S.SETTLED, BankRoute.DA, 60) == []


def test_maturity_is_nine_in_the_workspace_zone() -> None:
    due = maturity_due(date(2027, 3, 1), "Asia/Kolkata")
    assert due == datetime(2027, 3, 1, 3, 30, tzinfo=UTC)
    assert maturity_due(date(2027, 3, 1), "Not/AZone") == datetime(2027, 3, 1, 9, tzinfo=UTC)
    assert maturity_due(date(2027, 3, 1), None) == datetime(2027, 3, 1, 9, tzinfo=UTC)
    sid = uuid.UUID(int=7)
    assert maturity_key(sid, date(2027, 3, 1)).endswith(f"{sid}:2027-03-01")

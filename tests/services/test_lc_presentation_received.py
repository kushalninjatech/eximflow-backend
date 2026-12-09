"""Presentations received under an import LC (#350, ADR 0397 §9): the status machine, the
decision reminder one business day before the bank's deadline, and the currency check. Pure: no
database."""

from __future__ import annotations

import uuid
from datetime import UTC, date, datetime
from types import SimpleNamespace
from typing import Any, cast

import pytest

from app.core.exceptions import ConflictError, UnprocessableError
from app.core.rules_constants import LCPresentationReceivedStatus as S
from app.models.letter_of_credit import LetterOfCredit
from app.services.approval_service import InternalDecision
from app.services.calendars.business_days import calendar_for
from app.services.lc_presentation_received_service import (
    Move,
    _check_currency,
    _reason,
    _target,
    next_status,
    reminder_day,
    reminder_due,
    task_key,
    timer_key,
)

NOW = datetime(2027, 2, 1, 6, 0, tzinfo=UTC)


def test_status_machine() -> None:
    allowed: dict[tuple[Move, S], S] = {
        (Move.REFUSE, S.RECEIVED): S.REFUSED,
        (Move.APPROVAL_APPROVED, S.UNDER_REVIEW): S.ACCEPTED,
        (Move.APPROVAL_REJECTED, S.UNDER_REVIEW): S.RECEIVED,
        (Move.PAYABLE, S.ACCEPTED): S.PAYABLE,
        (Move.PAYMENT_RECORDED, S.PAYABLE): S.PAID,
        (Move.PAYMENT_CANCELLED, S.PAYABLE): S.ACCEPTED,
        (Move.PAYMENT_CANCELLED, S.PAID): S.ACCEPTED,
        (Move.CANCEL, S.RECEIVED): S.CANCELLED,
        (Move.CANCEL, S.REFUSED): S.CANCELLED,
        (Move.CANCEL, S.UNDER_REVIEW): S.CANCELLED,
    }
    for move in Move:
        for status in S:
            got = next_status(move, status)
            if move is Move.ACCEPT:
                expected = S.ACCEPTED if status is S.RECEIVED else None
            else:
                expected = allowed.get((move, status))
            assert got == expected, (move, status)
    # Accepting discrepant documents waits for an approval; only from `received`.
    assert next_status(Move.ACCEPT, S.RECEIVED, discrepant=True) is S.UNDER_REVIEW
    assert next_status(Move.ACCEPT, S.UNDER_REVIEW, discrepant=True) is None
    # Once accepted, payment is committed: no cancel, no new decision.
    for status in (S.ACCEPTED, S.PAYABLE, S.PAID, S.CANCELLED):
        assert next_status(Move.CANCEL, status) is None
        assert next_status(Move.REFUSE, status) is None


def test_reminder_is_one_business_day_before() -> None:
    gb = calendar_for("GB", date(2027, 2, 15))
    # Monday 15 Feb 2027 -> Friday 12 Feb (the weekend rolls back).
    assert reminder_day(date(2027, 2, 15), gb) == date(2027, 2, 12)
    # Wednesday -> Tuesday.
    assert reminder_day(date(2027, 2, 17), gb) == date(2027, 2, 16)
    # India: Wednesday 27 Jan 2027; Tuesday 26 Jan is Republic Day -> Monday 25 Jan.
    india = calendar_for("IN", date(2027, 1, 27))
    assert india.holiday_name(date(2027, 1, 26)) is not None
    assert reminder_day(date(2027, 1, 27), india) == date(2027, 1, 25)
    # A Friday-Saturday weekend (Saudi pack): Sunday's deadline -> Thursday.
    sa = calendar_for("SA", date(2027, 2, 14))
    assert sa.weekend == frozenset({4, 5})
    assert reminder_day(date(2027, 2, 14), sa) == date(2027, 2, 11)
    # The UAE moved to a Saturday-Sunday weekend: Monday's deadline -> Friday.
    ae = calendar_for("AE", date(2027, 2, 15))
    assert ae.weekend == frozenset({5, 6})
    assert reminder_day(date(2027, 2, 15), ae) == date(2027, 2, 12)
    # 09:00 workspace time, as UTC.
    assert reminder_due(date(2027, 2, 15), zone="Asia/Kolkata", country="GB", now=NOW) == datetime(
        2027, 2, 12, 3, 30, tzinfo=UTC
    )
    # An unknown zone or country still works (UTC, Sat-Sun weekend).
    assert reminder_due(date(2027, 2, 15), zone="Nowhere/Zone", country="", now=NOW) == datetime(
        2027, 2, 12, 9, 0, tzinfo=UTC
    )
    # A deadline today or past: due now.
    late = datetime(2027, 2, 15, 12, 0, tzinfo=UTC)
    assert reminder_due(date(2027, 2, 15), zone="UTC", country="GB", now=late) == late
    assert reminder_due(date(2027, 2, 1), zone="UTC", country="GB", now=late) == late


def test_reminder_task_is_keyed_by_the_date() -> None:
    key = timer_key(uuid.UUID(int=1))
    assert task_key(key, date(2027, 2, 15)) != task_key(key, date(2027, 2, 17))
    assert task_key(key, date(2027, 2, 15)).endswith(":2027-02-15")


def test_currency_must_be_the_lcs() -> None:
    lc = cast(LetterOfCredit, SimpleNamespace(currency="USD"))
    _check_currency(lc, "USD")
    with pytest.raises(UnprocessableError) as exc:
        _check_currency(lc, "EUR")
    assert exc.value.details["code"] == "presentation_currency_mismatch"


def test_reason_required() -> None:
    assert _reason("  Late shipment ") == "Late shipment"
    for blank in (None, "", "   "):
        with pytest.raises(UnprocessableError) as exc:
            _reason(blank)
        assert exc.value.details["code"] == "reason_required"


def _decision(payload: dict[str, Any], subject: uuid.UUID | None = None) -> InternalDecision:
    from app.core.approval_constants import ActionType

    return InternalDecision(
        approval_id=uuid.uuid4(),
        action_type=ActionType.ACCEPT_LC_DISCREPANCIES,
        subject_type="lc_presentation_received",
        subject_id=subject,
        payload=payload,
        approved=True,
    )


def test_applier_payload_must_name_the_presentation() -> None:
    pid = uuid.uuid4()
    assert _target(_decision({"presentation_id": str(pid), "version": 2}, pid)) == (pid, 2)
    for payload, subject in (
        ({"version": 2}, pid),
        ({"presentation_id": "nope", "version": 2}, pid),
        ({"presentation_id": str(pid), "version": 2}, uuid.uuid4()),
    ):
        with pytest.raises(ConflictError) as exc:
            _target(_decision(payload, subject))
        assert exc.value.details["code"] == "presentation_changed"

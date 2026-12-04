"""Cases (BM-168): the due-time function, the status table and the registries a new kind of record
and timer must be in. Hermetic."""

from __future__ import annotations

from datetime import UTC, datetime

import pytest

from app.core import copy
from app.core.constants import (
    CASE_ACTIVE_STATUSES,
    CASE_OVERDUE_TIMER,
    CASE_TRANSITIONS,
    DEFAULT_CASE_RESPONSE_HOURS,
    CasePriority,
    CaseStatus,
)
from app.core.numbering import DEFAULT_SERIES, render
from app.core.subjects import SUBJECTS, SubjectType
from app.services.case_service import compute_due_at, hours_for, transition_allowed
from app.services.case_timers import is_overdue, timer_key
from app.services.timer_handlers import default_registry

WEEKDAYS = {0, 1, 2, 3, 4}


def at(day: int, hour: int = 0, minute: int = 0, month: int = 12) -> datetime:
    return datetime(2026, month, day, hour, minute, tzinfo=UTC)


def test_calendar_hours_without_a_working_week() -> None:
    assert compute_due_at(at(1, 10), 4) == at(1, 14)
    assert compute_due_at(at(4, 22), 48) == at(6, 22)  # a Friday night runs into the weekend
    assert compute_due_at(at(1, 10), 4, working_days=set()) == at(1, 14)


@pytest.mark.parametrize(
    ("start", "hours", "expected"),
    [
        (at(1, 10), 4, at(1, 14)),  # Tuesday
        (at(4, 20), 8, at(7, 4)),  # Friday 20:00: 4h of Friday, the weekend is skipped, 4h Monday
        (at(5, 12), 4, at(7, 4)),  # Saturday: starts Monday 00:00
        (at(6, 23, 30), 1, at(7, 1)),  # Sunday night: Monday 00:00 + 1h
        (at(7, 9), 24, at(8, 9)),
        (at(3, 9), 48, at(7, 9)),  # Thursday + 48h -> Friday is 15h, weekend skipped
    ],
)
def test_working_days_skip_the_weekend(start: datetime, hours: int, expected: datetime) -> None:
    assert compute_due_at(start, hours, working_days=WEEKDAYS) == expected


def test_working_days_follow_the_workspace_time_zone() -> None:
    # Friday 22:00 UTC is already Saturday 03:30 in Kolkata: the clock starts Monday 00:00 local.
    start = at(4, 22)
    assert compute_due_at(start, 2, tz="Asia/Kolkata", working_days=WEEKDAYS) == at(6, 20, 30)
    # An unknown zone falls back to UTC: Friday 22:00 + 2h is exactly the start of Saturday.
    assert compute_due_at(start, 2, tz="Nowhere/Land", working_days=WEEKDAYS) == at(5, 0)


def test_priority_hours_default_and_override() -> None:
    assert hours_for("urgent", {}) == 4
    assert hours_for("high", {"high": 8}) == 8
    assert hours_for("low", {"low": 0}) == DEFAULT_CASE_RESPONSE_HOURS["low"]
    assert hours_for("normal", {"normal": True}) == 48
    assert set(DEFAULT_CASE_RESPONSE_HOURS) == {p.value for p in CasePriority}


def test_transition_table() -> None:
    assert set(CASE_TRANSITIONS) == set(CaseStatus)
    allowed = {(a.value, b.value) for a, targets in CASE_TRANSITIONS.items() for b in targets}
    assert ("open", "resolved") in allowed
    assert ("resolved", "closed") in allowed
    assert ("closed", "reopened") in allowed
    assert ("reopened", "open") in allowed
    assert ("open", "closed") not in allowed
    assert ("closed", "open") not in allowed
    assert not any(a == b for a, b in allowed)
    assert transition_allowed("waiting_on_us", "waiting_on_party")
    assert not transition_allowed("resolved", "open")


def test_overdue_only_while_unresolved() -> None:
    due = at(1, 12)
    assert is_overdue("open", due, at(1, 13))
    assert not is_overdue("open", due, at(1, 11))
    assert not is_overdue("open", None, at(1, 13))
    assert not is_overdue("resolved", due, at(1, 13))
    assert not is_overdue("closed", due, at(1, 13))
    assert CaseStatus.REOPENED in CASE_ACTIVE_STATUSES


def test_timer_key_names_the_case_and_deadline() -> None:
    import uuid

    cid = uuid.uuid4()
    assert timer_key(cid, at(1, 12)) != timer_key(cid, at(1, 13))
    assert timer_key(cid, at(1, 12)) == timer_key(cid, at(1, 12))


def test_registries_know_the_new_kinds() -> None:
    assert CASE_OVERDUE_TIMER in default_registry().kinds()
    assert copy.TIMER_KIND_LABELS[CASE_OVERDUE_TIMER]
    assert SUBJECTS[SubjectType.CASE].read.value == "trade:read"
    assert SUBJECTS[SubjectType.CASE].write.value == "trade:write"
    assert copy.SUBJECT_LABELS["case"] == "Case"
    template, _ = DEFAULT_SERIES["case"]
    assert render(template, 1, datetime(2026, 12, 4, tzinfo=UTC).date(), 4) == "CASE-26-0001"
    for status in CaseStatus:
        assert copy.CASE_STATUS_LABELS[status.value]


def test_calendar_skips_weekends_and_holidays() -> None:
    from datetime import date

    from app.services.calendars.business_days import calendar_for

    india = calendar_for("IN", date(2026, 12, 4))
    assert compute_due_at(at(4, 10), 24, calendar=india) == at(7, 10)  # Friday into Monday
    assert compute_due_at(at(24, 10), 24, calendar=india) == at(28, 10)  # 25 Dec is a holiday

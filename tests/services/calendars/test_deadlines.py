from __future__ import annotations

from datetime import UTC, date, datetime, timedelta
from zoneinfo import ZoneInfo

import pytest

from app.packs.facts import (
    DayCount,
    Deadline,
    DeadlineEvent,
    FilingDeadline,
    StartEvent,
    TransportMode,
)
from app.services.calendars import calendar_for, due_date, end_of_day, filing_due, hours_before

US = calendar_for("US", date(2026, 1, 1))


def test_ac4_calendar_days() -> None:
    d = Deadline(start=StartEvent.EXPORT, rule="30 days", days=30)
    assert due_date(d, date(2026, 11, 20), US) == date(2026, 12, 20)  # Sunday: no rolling


def test_ac4_working_days() -> None:
    d = Deadline(
        start=StartEvent.EXPORT, rule="10 working days", days=10, day_count=DayCount.WORKING
    )
    assert due_date(d, date(2026, 11, 20), US) == date(2026, 12, 7)


@pytest.mark.parametrize(
    ("start", "months", "expected"),
    [
        (date(2026, 1, 31), 3, date(2026, 4, 30)),
        (date(2026, 1, 31), 1, date(2026, 2, 28)),
        (date(2028, 1, 31), 1, date(2028, 2, 29)),
        (date(2026, 11, 30), 3, date(2027, 2, 28)),
        (date(2026, 12, 15), 12, date(2027, 12, 15)),
    ],
)
def test_ac4_months_clamped(start: date, months: int, expected: date) -> None:
    d = Deadline(start=StartEvent.EXPORT, rule="months", months=months)
    assert due_date(d, start, US) == expected


def test_ac4_end_of_month() -> None:
    d = Deadline(
        start=StartEvent.CUSTOMS_CLEARANCE, rule="end of 2nd month", months=2, end_of_month=True
    )
    assert due_date(d, date(2026, 3, 10), US) == date(2026, 5, 31)
    days = Deadline(start=StartEvent.EXPORT, rule="45 days, month end", days=45, end_of_month=True)
    assert due_date(days, date(2026, 2, 1), US) == date(2026, 3, 31)


def test_ac5_dst_and_end_of_day() -> None:
    ny = ZoneInfo("America/New_York")
    rule = FilingDeadline(
        mode=TransportMode.SEA, event=DeadlineEvent.LOADING, rule="24 h", hours_before=24
    )
    loading = datetime(2027, 3, 14, 12, 0, tzinfo=ny)  # EDT (UTC-4), the day clocks went forward
    due = filing_due(rule, loading, "America/New_York")
    assert due.astimezone(UTC) == datetime(2027, 3, 13, 16, 0, tzinfo=UTC)
    assert due.utcoffset() == timedelta(hours=-5)  # EST the day before
    assert due.hour == 11

    kolkata = datetime(2026, 12, 3, 2, 0, tzinfo=ZoneInfo("Asia/Kolkata"))
    out = end_of_day(kolkata, -1, "Asia/Kolkata")
    assert out == datetime(2026, 12, 2, 23, 59, 59, tzinfo=ZoneInfo("Asia/Kolkata"))
    assert out.utcoffset() == timedelta(hours=5, minutes=30)
    # the event's local day in the port zone decides, not the event's own zone
    assert end_of_day(datetime(2026, 12, 2, 22, 0, tzinfo=UTC), -1, "Asia/Kolkata").day == 2


def test_filing_due_end_of_day_rule_uses_port_zone() -> None:
    rule = FilingDeadline(
        mode=TransportMode.SEA, event=DeadlineEvent.ARRIVAL, rule="day before", end_of_day_offset=-1
    )
    out = filing_due(rule, datetime(2026, 12, 3, 20, 0, tzinfo=UTC), "Asia/Shanghai")
    assert out == datetime(2026, 12, 3, 23, 59, 59, tzinfo=ZoneInfo("Asia/Shanghai"))


def test_hours_before_keeps_event_zone() -> None:
    at = datetime(2026, 12, 3, 12, 0, tzinfo=ZoneInfo("Asia/Shanghai"))
    assert hours_before(at, 24) == at - timedelta(days=1)
    assert hours_before(at, 24).tzinfo == at.tzinfo


def test_ac7_naive_refused() -> None:
    naive = datetime(2026, 12, 3, 12, 0)  # noqa: DTZ001 - the case under test
    rule = FilingDeadline(
        mode=TransportMode.SEA, event=DeadlineEvent.LOADING, rule="24 h", hours_before=24
    )
    with pytest.raises(ValueError, match="aware"):
        hours_before(naive, 24)
    with pytest.raises(ValueError, match="aware"):
        end_of_day(naive, -1, "Asia/Kolkata")
    with pytest.raises(ValueError, match="aware"):
        filing_due(rule, naive, "Asia/Shanghai")
    with pytest.raises(ValueError, match="offset_days"):
        end_of_day(datetime(2026, 12, 3, tzinfo=UTC), 1, "Asia/Kolkata")

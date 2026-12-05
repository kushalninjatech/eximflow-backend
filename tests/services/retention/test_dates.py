"""Retention start dates (ADR 0282): calendar and fiscal year ends, and whole years added."""

from __future__ import annotations

from datetime import date

import pytest

from app.packs.facts import StartEvent
from app.services.retention.dates import (
    RecordDates,
    add_years,
    assumed_start,
    end_of_fiscal_year,
    start_of,
)


@pytest.mark.parametrize(
    ("day", "start_month", "end"),
    [
        (date(2026, 1, 1), 1, date(2026, 12, 31)),
        (date(2026, 12, 31), 1, date(2026, 12, 31)),
        (date(2026, 3, 31), 4, date(2026, 3, 31)),
        (date(2026, 4, 1), 4, date(2027, 3, 31)),
        (date(2026, 6, 30), 7, date(2026, 6, 30)),
        (date(2026, 7, 1), 7, date(2027, 6, 30)),
        (date(2027, 3, 1), 3, date(2028, 2, 29)),
        (date(2026, 2, 15), 3, date(2026, 2, 28)),
        (date(2026, 12, 1), 12, date(2027, 11, 30)),
    ],
)
def test_end_of_fiscal_year(day: date, start_month: int, end: date) -> None:
    assert end_of_fiscal_year(day, start_month) == end


@pytest.mark.parametrize("month", [0, 13])
def test_fiscal_year_start_month_is_checked(month: int) -> None:
    with pytest.raises(ValueError, match="1-12"):
        end_of_fiscal_year(date(2026, 1, 1), month)
    with pytest.raises(ValueError, match="1-12"):
        RecordDates(fiscal_year_start_month=month)


@pytest.mark.parametrize(
    ("day", "years", "until"),
    [
        (date(2026, 6, 15), 8, date(2034, 6, 15)),
        (date(2026, 12, 31), 10, date(2036, 12, 31)),
        (date(2028, 2, 29), 7, date(2035, 2, 28)),  # month end stays the month end
        (date(2027, 2, 28), 1, date(2028, 2, 29)),  # ... so a period is never shorter
        (date(2026, 4, 30), 6, date(2032, 4, 30)),
        (date(2026, 1, 28), 2, date(2028, 1, 28)),
    ],
)
def test_add_years(day: date, years: int, until: date) -> None:
    assert add_years(day, years) == until


def test_assumed_start_takes_the_latest_held_trade_date() -> None:
    facts = RecordDates(
        fiscal_year_start_month=1,
        exported_on=date(2027, 1, 5),
        import_entry_on=date(2026, 3, 1),
        cleared_on=date(2027, 2, 1),
    )
    assert assumed_start(date(2026, 11, 1), facts) == date(2027, 2, 1)
    assert assumed_start(date(2026, 11, 1), RecordDates()) == date(2026, 12, 31)


def test_every_start_event_gives_a_date() -> None:
    for event in StartEvent:
        start, _ = start_of(event, date(2026, 6, 15), RecordDates(fiscal_year_start_month=4))
        assert start >= date(2026, 6, 15)

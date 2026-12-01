"""A number an import keeps must never be one the workspace's own series could still issue
(ADR 0112 §4): same period at or above the next value, or any later period."""

from __future__ import annotations

from datetime import date

import pytest

from app.core.constants import NumberingReset
from app.core.numbering import SeriesState, could_issue

TODAY = date(2026, 12, 2)  # fiscal year 26-27 with an April start


def state(
    template: str,
    reset: NumberingReset,
    next_value: int,
    period: str | None,
) -> SeriesState:
    return SeriesState(template=template, reset=reset, next_value=next_value, period_label=period)


INVOICE = state("INV/{fy}/{seq:4}", NumberingReset.FISCAL_YEAR, 12, "26-27")
SHIPMENT = state("EXP-{seq:4}", NumberingReset.NEVER, 41, None)


@pytest.mark.parametrize(
    ("series", "number", "expected"),
    [
        (INVOICE, "INV/26-27/0012", True),  # the next one
        (INVOICE, "INV/26-27/0042", True),  # ahead of the series
        (INVOICE, "inv/26-27/0042", True),  # case doesn't matter
        (INVOICE, "INV/26-27/0011", False),  # already issued (or skipped) by the series
        (INVOICE, "INV/25-26/0900", False),  # an earlier fiscal year never comes back
        (INVOICE, "INV/27-28/0001", True),  # a later year: the series will issue it
        (INVOICE, "INV/26-27/12345", True),  # more digits than the padding is still the series
        (INVOICE, "EXP/26-27/0042", False),  # another prefix
        (INVOICE, "INV-26-27-0042", False),
        (INVOICE, "OLD-INV-7", False),
        (SHIPMENT, "EXP-0041", True),
        (SHIPMENT, "EXP-0040", False),
        (SHIPMENT, "EXP-9999", True),
        (SHIPMENT, "EXP-41", False),  # the series pads to 4 digits: it never writes EXP-41
        (SHIPMENT, "IMP-0100", False),
    ],
)
def test_could_issue(series: SeriesState, number: str, expected: bool) -> None:
    assert could_issue(series, number, today=TODAY, fiscal_year_start_month=4) is expected


def test_a_new_period_restarts_the_sequence() -> None:
    # The stored period is last year's: this year's numbering starts again at 1.
    stale = state("INV/{fy}/{seq:4}", NumberingReset.FISCAL_YEAR, 900, "25-26")
    assert could_issue(stale, "INV/26-27/0001", today=TODAY, fiscal_year_start_month=4)


def test_calendar_year_templates() -> None:
    quotes = state("QT-{yy}-{seq:3}", NumberingReset.CALENDAR_YEAR, 5, "2026")
    assert could_issue(quotes, "QT-26-005", today=TODAY, fiscal_year_start_month=4)
    assert not could_issue(quotes, "QT-26-004", today=TODAY, fiscal_year_start_month=4)
    assert not could_issue(quotes, "QT-25-900", today=TODAY, fiscal_year_start_month=4)
    assert could_issue(quotes, "QT-27-001", today=TODAY, fiscal_year_start_month=4)
    full = state("SO/{yyyy}/{seq:4}", NumberingReset.CALENDAR_YEAR, 5, "2026")
    assert could_issue(full, "SO/2026/0005", today=TODAY, fiscal_year_start_month=1)
    assert not could_issue(full, "SO/2025/0005", today=TODAY, fiscal_year_start_month=1)


def test_long_fiscal_year_label() -> None:
    series = state("PI/{fyyyy}/{seq:3}", NumberingReset.FISCAL_YEAR, 3, "26-27")
    assert could_issue(series, "PI/2026-27/003", today=TODAY, fiscal_year_start_month=4)
    assert not could_issue(series, "PI/2026-27/002", today=TODAY, fiscal_year_start_month=4)
    assert not could_issue(series, "PI/2025-26/099", today=TODAY, fiscal_year_start_month=4)


def test_a_template_that_never_resets_ignores_year_tokens_in_the_period() -> None:
    # A year token in a never-resetting template is decoration; the sequence never restarts.
    odd = state("X-{yyyy}-{seq:3}", NumberingReset.NEVER, 10, None)
    assert could_issue(odd, "X-2027-010", today=TODAY, fiscal_year_start_month=4)
    assert not could_issue(odd, "X-2027-009", today=TODAY, fiscal_year_start_month=4)

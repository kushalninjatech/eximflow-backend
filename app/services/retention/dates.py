"""Start dates of retention periods (ADR 0282): when a record's retention starts, from what the
product holds about the record.

A start event the product can compute exactly (the record's own date, the end of its calendar or
fiscal year, a customs declaration's exit, entry, clearance or acceptance date) gives an exact
start. Any other event (the annual return's due date, a filing deadline, the end of a tax year,
the end of the transaction, a claim's payment, the time of supply) is **assumed**: the start is
the latest of the end of the record's fiscal year and every trade date held for the record, and
the decision says `start_assumed=True`, never silently.

Pure: dates in, dates out.
"""

from __future__ import annotations

import calendar
from dataclasses import dataclass
from datetime import date

from app.packs.facts import StartEvent


@dataclass(frozen=True, slots=True, kw_only=True)
class RecordDates:
    """What the product holds about a record besides its own date. None: not held."""

    fiscal_year_start_month: int = 1  # of the legal entity that keeps the record
    exported_on: date | None = None  # the goods left: customs exit, else the BL on-board date
    import_entry_on: date | None = None  # the import declaration's date
    cleared_on: date | None = None  # customs release
    declaration_accepted_on: date | None = None  # the declaration's (acceptance) date

    def __post_init__(self) -> None:
        if not 1 <= self.fiscal_year_start_month <= 12:
            raise ValueError("fiscal_year_start_month must be 1-12")


def end_of_month(day: date) -> date:
    return day.replace(day=calendar.monthrange(day.year, day.month)[1])


def end_of_calendar_year(day: date) -> date:
    return date(day.year, 12, 31)


def end_of_fiscal_year(day: date, start_month: int) -> date:
    """The last day of the fiscal year (starting on the 1st of `start_month`) that holds `day`."""
    if not 1 <= start_month <= 12:
        raise ValueError("start_month must be 1-12")
    if start_month == 1:
        return end_of_calendar_year(day)
    closing_month = start_month - 1
    year = day.year + 1 if day.month >= start_month else day.year
    return end_of_month(date(year, closing_month, 1))


def add_years(day: date, years: int) -> date:
    """`years` whole years after `day`. A period that starts on a month's last day ends on that
    month's last day (28 February 2027 + 1 year = 29 February 2028), so it is never shorter."""
    target = date(day.year + years, day.month, 1)
    if day == end_of_month(day):
        return end_of_month(target)
    return target.replace(day=min(day.day, calendar.monthrange(target.year, target.month)[1]))


# Events whose date is one of the record's own facts: the fact, when the product holds it.
_HELD: dict[StartEvent, str] = {
    StartEvent.EXPORT: "exported_on",
    StartEvent.IMPORT_ENTRY: "import_entry_on",
    StartEvent.CUSTOMS_CLEARANCE: "cleared_on",
    StartEvent.DECLARATION_ACCEPTANCE: "declaration_accepted_on",
}


def assumed_start(record_date: date, facts: RecordDates) -> date:
    """Where an exact start can't be computed: the end of the record's fiscal year, or a later
    trade date held for the record."""
    held = (
        facts.exported_on,
        facts.import_entry_on,
        facts.cleared_on,
        facts.declaration_accepted_on,
    )
    fiscal_year_end = end_of_fiscal_year(record_date, facts.fiscal_year_start_month)
    return max((fiscal_year_end, *(d for d in held if d is not None)))


def start_of(event: StartEvent, record_date: date, facts: RecordDates) -> tuple[date, bool]:
    """The day a retention period starts, and whether that day is assumed."""
    match event:
        case StartEvent.ISSUE | StartEvent.INVOICE_DATE:
            return record_date, False
        case StartEvent.END_OF_CALENDAR_YEAR:
            return end_of_calendar_year(record_date), False
        case StartEvent.END_OF_FISCAL_YEAR:
            return end_of_fiscal_year(record_date, facts.fiscal_year_start_month), False
        case _ if event in _HELD:
            held: date | None = getattr(facts, _HELD[event])
            if held is not None:
                return held, False
    return assumed_start(record_date, facts), True

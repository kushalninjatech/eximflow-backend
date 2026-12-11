# 0280 · Business-day calendars and deadline arithmetic

> This is the ADR that ADR 0230 refers to as "0232 (calendars)".

- Status: accepted
- Date: 2026-12-03
- Extends: ADR 0230 (pack framework v2: the `calendar` fact), ADR 0250 (global from day one)
- Ticket: #26 (epic #7)

## Context

Evidence tasks, advance filings (ISF, ENS), the deadlines calendar and every country deadline need
one answer to "when is this due?": N working days in country X, "H hours before event E at port
P", and pack `Deadline` rules. The codebase had no business-day arithmetic. ADR 0230 fixed the
split: a pack's `PackCalendar` carries only the weekend and where the holidays come from; the
arithmetic belongs in the core.

## Decision

1. **Package `app/services/calendars/`**, pure: no DB, no clock reads (callers pass dates and
   aware datetimes). `business_days.py` holds `CountryCalendar` and `calendar_for`;
   `deadlines.py` holds `due_date`, `hours_before`, `end_of_day` and `filing_due`.
2. **Holidays come from the `holidays` package** (vacanza/holidays, MIT), pinned at **0.109**.
   0.110 was released on 2026-12-01 but requires `python-dateutil>=4`, which conflicts with
   Celery's pin (`==2.9.0.post0`); 0.109 is the newest release that resolves. Every country that
   has a pack today is supported. Holidays are cached per (country, subdivision, year) with
   `lru_cache` and returned read-only. Names are asked in English (`language="en_US"`; the package
   falls back to the country's own language where it has no English), because `holiday_name`
   feeds the calendar and deadline UI.
3. **The pack is read through `get_pack(code).calendar_on(day)`.** `holiday_country=None` (the EU
   union row) means the country asked for; an ISO 3166-2 subdivision such as `GB-NIR` is passed to
   `holidays` as `NIR`. No jurisdiction branching in the core.
4. **No calendar row in force: Saturday-Sunday, no holidays, `calendar_known=False`** so callers
   can show "calendar not confirmed". Empty is never read as "no rule" (ADR 0230 section 6).
   When a calendar row is in force but names a holiday country or subdivision the package cannot
   answer for, `holidays_known=False` (the weekend still applies, holidays are unknown); an
   inventory test asserts every pack's row, every EU member state and XI, resolves.
5. **Overrides are inputs**, not reads: `extra_holidays` makes a day non-business (named
   "Workspace holiday" when no public holiday falls there) and `removed_holidays` makes a public
   holiday a business day. Where they are stored is another ticket.
6. **Counting.** `add_business_days(start, n)` counts business days after `start`; `n=0` rolls
   forward to a business day; `business_days_between(start, end)` counts the days in
   `(start, end]` (negative when `end` precedes `start`), so the two invert each other.
7. **`due_date`**: calendar days, working days (this calendar) or months (day clamped to the
   month end, Jan 31 + 1 month = Feb 28/29); `end_of_month` then moves the result to the last day
   of its month. Calendar-day and month results are not rolled to a business day.
8. **Time.** Naive datetimes raise `ValueError`. `hours_before` subtracts elapsed time in UTC and
   returns the event's zone, so it is correct across DST. `end_of_day` is 23:59:59 on the event's
   local day in the given IANA zone plus the offset (0 to -30). `filing_due` returns an aware
   datetime in the port's zone. The zone is an input; port zones are another ticket.

## Consequences

- One new dependency (`holidays`, MIT). Holiday data ages with the package version; bumping it is
  a normal dependency update.
- Pack weekends are still `to_verify` facts; the arithmetic is right once they are confirmed.
- A span that crosses a pack's weekend change (for example UAE, Friday-Saturday to Saturday-Sunday
  on 2022-01-01) is counted with the calendar in force on the `calendar_for` date for every day
  it touches. Acceptable under the contract; callers pass the start date.
- Calendar-day and month deadlines that land on a weekend or holiday are not rolled forward, yet
  many customs rules say "next working day". `Deadline` cannot express that today. Follow-up: add
  a roll-forward flag to `Deadline` (pack framework change) and apply it in `due_date`.

## Amendment (#970): pack-supplied dates

- `PackCalendar` gains `extra_holidays` (`PackHoliday(day, name)`, dates the `holidays` package
  lacks) and `extra_working_days` (swapped working days, e.g. a working Saturday). A day is never
  in both. They carry the fact's provenance and validity window.
- Pack dates are merged with the package, never a replacement. Precedence on a day, highest first:
  workspace `extra_holidays`, workspace `removed_holidays` (business unless weekend), pack
  `extra_working_days`, then package holiday, pack holiday or weekend (non-business).
- Names: the package's name wins when both name a day; a pack-only holiday returns the pack's.
- `holidays_known` is per year (`CountryCalendar.holidays_known_in`): true when the package
  returns a date for the year or the pack lists a holiday in it. A pack that lists dates for a
  year the package lacks must list the whole gazette for that year. `calendar_for` passes the
  year of `on`.
- Known edges: a workspace REMOVE on a pack working Saturday gives a non-business day (the
  precedence above: the removal is business "unless weekend"). `holidays_known` reflects only the
  year of the `calendar_for` date, so a deadline that crosses into a year with no dates does not
  warn.

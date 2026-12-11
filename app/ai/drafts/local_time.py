"""A date and time as a source writes it, to UTC (ADR 0456 "Draft with AI"; #694). Pure.

A booking confirmation states cut-offs and sailing dates in the local time of a port ("SI cut-off
12/12 14:00"). Code, not the model, turns that into an instant:

- an explicit offset or zone in the text (`+05:30`, `UTC`, `Z`, `GMT+1`, a few named zones) wins;
- otherwise the time is read in the port's IANA time zone (`ports.time_zone`); without one the
  caller gets `port_timezone_unknown`: never a guess;
- a day and month both 12 or below are read in the order the source's other dates show (a `13/12`
  elsewhere means day first); no such date means `ambiguous_date`;
- a date without a year takes the one year the source states; none or several: `ambiguous_date`;
- a date without a time is `not_stated`, never midnight.
"""

from __future__ import annotations

import re
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta, timezone
from typing import Literal
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

Reason = Literal["ambiguous_date", "not_stated", "invalid_value", "port_timezone_unknown"]

_MONTHS = {
    "jan": 1, "january": 1,
    "feb": 2, "february": 2,
    "mar": 3, "march": 3,
    "apr": 4, "april": 4,
    "may": 5,
    "jun": 6, "june": 6,
    "jul": 7, "july": 7,
    "aug": 8, "august": 8,
    "sep": 9, "sept": 9, "september": 9,
    "oct": 10, "october": 10,
    "nov": 11, "november": 11,
    "dec": 12, "december": 12,
}  # fmt: skip
_MONTH_NAMES = ("Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec")

# Zone abbreviations taken as written (minutes east of UTC). Others are not guessed: a three to
# five letter zone right after the time that is not listed here is `invalid_value`.
_ZONES = {
    "UTC": 0, "GMT": 0, "Z": 0, "WET": 0,
    "CET": 60, "WEST": 60, "BST": 60,
    "CEST": 120, "EET": 120, "SAST": 120,
    "EEST": 180, "MSK": 180,
    "IST": 330,
    "ICT": 420, "WIB": 420,
    "SGT": 480, "HKT": 480, "PHT": 480, "AWST": 480,
    "JST": 540, "KST": 540,
    "AEST": 600, "AEDT": 660,
    "NZST": 720, "NZDT": 780,
    "EST": -300, "EDT": -240, "PST": -480, "PDT": -420,
}  # fmt: skip
_IGNORED_TAIL = frozenset({"HRS", "HOURS", "HR", "LT", "LOCAL", "AM", "PM", "ETD", "ETA"})

_TIME_PATTERNS = (
    re.compile(r"(?<!\d)(?P<h>\d{1,2}):(?P<m>\d{2})(?::\d{2})?\s*(?P<ap>[ap]\.?m\.?)?", re.I),
    re.compile(r"(?<!\d)(?P<h>\d{1,2})h(?P<m>\d{2})(?!\d)", re.I),
    re.compile(r"(?<!\d)(?P<h>[01]\d|2[0-3])(?P<m>[0-5]\d)\s*(?:hrs?|hours|h)\b", re.I),
    re.compile(r"(?<!\d)(?P<h>\d{1,2})\s*(?P<ap>[ap]\.?m\.?)(?![a-z])(?P<m>)", re.I),
)
_ISO_DATE = re.compile(r"(?<!\d)(\d{4})[-/.](\d{1,2})[-/.](\d{1,2})(?!\d)")
_DAY_MONTH_NAME = re.compile(
    r"(?<!\d)(\d{1,2})(?:st|nd|rd|th)?[\s.-]*([A-Za-z]{3,9})\.?(?:[\s,.-]*(\d{4}|\d{2})(?!\d))?"
)
_MONTH_NAME_DAY = re.compile(
    r"(?<![A-Za-z])([A-Za-z]{3,9})\.?\s+(\d{1,2})(?:st|nd|rd|th)?(?:,?\s+(\d{4}))?(?!\d)"
)
_NUMERIC_DATE = re.compile(r"(?<!\d)(\d{1,2})([/.-])(\d{1,2})(?:\2(\d{4}|\d{2}))?(?!\d)")
_YEAR = re.compile(r"(?<!\d)(20\d{2})(?!\d)")
_OFFSET = re.compile(r"^\s*(?:(?:UTC|GMT)\s*)?([+-])(\d{1,2})(?::?([0-5]\d))?(?![\d])", re.I)
_BARE_OFFSET = re.compile(r"^\s*([+-])(\d{2}):?([0-5]\d)(?!\d)")
_ZONE_WORD = re.compile(r"^\s*(?:hrs?\b|hours\b|h\b)?\s*\(?([A-Za-z]{1,5})\)?(?![A-Za-z])")
_DIGITS = re.compile(r"\d+")


class TimeProblemError(Exception):
    def __init__(self, reason: Reason) -> None:
        super().__init__(reason)
        self.reason: Reason = reason


@dataclass(frozen=True, slots=True)
class Converted:
    utc: datetime
    explicit: bool  # the text itself named the offset or zone


def _time(text: str) -> tuple[int, int, str]:
    """The first time of day: hour, minute and the text after it."""
    for pattern in _TIME_PATTERNS:
        found = pattern.search(text)
        if found is None:
            continue
        hour, minute = int(found["h"]), int(found["m"] or 0)
        ap = (found.groupdict().get("ap") or "").lower().replace(".", "")
        if ap:
            if not 1 <= hour <= 12:
                raise TimeProblemError("invalid_value")
            hour = hour % 12 + (12 if ap == "pm" else 0)
        if hour > 23 or minute > 59:
            raise TimeProblemError("invalid_value")
        return hour, minute, text[: found.start()] + " " + text[found.end() :]
    raise TimeProblemError("not_stated")


def _offset(tail: str, zone: str | None = None) -> int | None:
    """Minutes east of UTC that the text right after the time names, else None."""
    named = _OFFSET.match(tail) or _BARE_OFFSET.match(tail)
    if named is not None:
        sign, hours, minutes = named.group(1), int(named.group(2)), int(named.group(3) or 0)
        if hours > 14:
            return None  # "14:00 -16:00" is a range, not an offset
        total = hours * 60 + minutes
        return -total if sign == "-" else total
    word = _ZONE_WORD.match(tail)
    if word is None:
        return None
    abbr = word.group(1).upper()
    if abbr == "IST" and zone not in ("Asia/Kolkata", "Asia/Calcutta"):
        raise TimeProblemError("invalid_value")  # IST is also Irish and Israel time
    if abbr in _ZONES:
        return _ZONES[abbr]
    if len(abbr) >= 3 and abbr not in _IGNORED_TAIL and abbr.isupper():
        # A named zone this code does not know: never read it as the port's own time.
        raise TimeProblemError("invalid_value")
    return None


def _hint_order(context: str) -> Literal["dmy", "mdy"] | None:
    """The day/month order the source's own numeric dates show, if they agree."""
    day_first = month_first = False
    for a, sep, b, year in _NUMERIC_DATE.findall(context):
        if sep == "." and not year:
            continue  # "13.5" is a number, not a date
        first, second = int(a), int(b)
        if first > 12 >= second:
            day_first = True
        elif second > 12 >= first:
            month_first = True
    if day_first == month_first:
        return None
    return "dmy" if day_first else "mdy"


def _year(context: str) -> int:
    years = {int(y) for y in _YEAR.findall(context)}
    if len(years) != 1:
        raise TimeProblemError("ambiguous_date")
    return next(iter(years))


def _full_year(raw: str) -> int:
    value = int(raw)
    return value + 2000 if value < 100 else value


def _date(text: str, context: str) -> tuple[int, int, int]:
    """Year, month, day of the first date in `text`."""
    found = _ISO_DATE.search(text)
    if found is not None:
        return int(found[1]), int(found[2]), int(found[3])
    named = _DAY_MONTH_NAME.search(text)
    while named is not None:
        month = _MONTHS.get(named[2].lower())
        if month is not None:
            year = _full_year(named[3]) if named[3] else _year(context)
            return year, month, int(named[1])
        named = _DAY_MONTH_NAME.search(text, named.start() + 1)
    named = _MONTH_NAME_DAY.search(text)
    while named is not None:
        month = _MONTHS.get(named[1].lower())
        if month is not None:
            year = _full_year(named[3]) if named[3] else _year(context)
            return year, month, int(named[2])
        named = _MONTH_NAME_DAY.search(text, named.start() + 1)
    numeric = _NUMERIC_DATE.search(text)
    if numeric is None:
        raise TimeProblemError("not_stated")
    first, second = int(numeric[1]), int(numeric[3])
    if first > 12 and second > 12:
        raise TimeProblemError("invalid_value")
    if first > 12:
        order: Literal["dmy", "mdy"] | None = "dmy"
    elif second > 12:
        order = "mdy"
    elif first == second:
        order = "dmy"
    else:
        order = _hint_order(context)
    if order is None:
        raise TimeProblemError("ambiguous_date")
    day, month = (first, second) if order == "dmy" else (second, first)
    year = _full_year(numeric[4]) if numeric[4] else _year(context)
    return year, month, day


def quoted_offsets(quotes: Sequence[str], zone: str | None) -> set[int]:
    """The offsets (minutes east of UTC) that the quotes themselves write after a time."""
    found: set[int] = set()
    for quote in quotes:
        try:
            offset = _offset(_tail_after_time(" ".join(quote.split())), zone)
        except TimeProblemError:
            continue
        if offset is not None:
            found.add(offset)
    return found


def to_utc(
    raw: str,
    *,
    context: str = "",
    zone: str | None = None,
    quotes: Sequence[str] | None = None,
) -> Converted:
    """`raw` (a date and time as written) as an instant. `context` is the whole source text (for
    the year and the day/month order); `zone` the IANA zone of the port the time is local to."""
    text = " ".join(raw.split())
    hour, minute, rest = _time(text)
    year, month, day = _date(rest, f"{context}\n{text}")
    # What follows the time (offset or zone), looked up in the original text.
    tail = _tail_after_time(text)
    offset = _offset(tail, zone)
    if offset is not None and quotes is not None and offset not in quoted_offsets(quotes, zone):
        offset = None
    try:
        local = datetime(year, month, day, hour, minute, tzinfo=UTC)
    except ValueError:
        raise TimeProblemError("invalid_value") from None
    if offset is not None:
        aware = local.replace(tzinfo=timezone(timedelta(minutes=offset)))
        return Converted(aware.astimezone(UTC), True)
    if not zone:
        raise TimeProblemError("port_timezone_unknown")
    try:
        tz = ZoneInfo(zone)
    except (ZoneInfoNotFoundError, ValueError, OSError):
        raise TimeProblemError("port_timezone_unknown") from None
    aware = local.replace(tzinfo=tz)
    instant = aware.astimezone(UTC)
    if instant.astimezone(tz).replace(tzinfo=UTC) != local:
        raise TimeProblemError("invalid_value")  # the clocks skipped this time (DST start)
    return Converted(instant, False)


def _tail_after_time(text: str) -> str:
    for pattern in _TIME_PATTERNS:
        found = pattern.search(text)
        if found is not None:
            return text[found.end() :]
    return ""


def local_text(utc: datetime, zone: str | None) -> str:
    """`12 Dec 2026 14:00` in the port's zone, or `12 Dec 2026 08:30 UTC` without one."""
    if zone:
        try:
            shown = utc.astimezone(ZoneInfo(zone))
        except (ZoneInfoNotFoundError, ValueError, OSError):
            shown = utc
        else:
            return f"{shown.day} {_MONTH_NAMES[shown.month - 1]} {shown.year} {shown:%H:%M}"
    return f"{utc.day} {_MONTH_NAMES[utc.month - 1]} {utc.year} {utc:%H:%M} UTC"


def instant(value: str) -> datetime | None:
    """A timezone-aware ISO string (what `to_utc` offers) as UTC, else None."""
    try:
        parsed = datetime.fromisoformat(value)
    except ValueError:
        return None
    return parsed.astimezone(UTC) if parsed.tzinfo is not None else None


def digits_in(value: str, context: str) -> bool:
    """Every number the value writes is a number the source writes (a made-up year or time is
    not)."""
    known = {int(d) for d in _DIGITS.findall(context)}
    return all(int(d) in known for d in _DIGITS.findall(value))

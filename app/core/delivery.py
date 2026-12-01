"""Delivery timing rules for the outbox dispatcher — pure (BUILD_PROMPT §3.3, §8.7).

- Quiet hours in the recipient's local time: automatic messages wait until the window ends.
- Exponential backoff with jitter for retries.
- A recipient's time zone, from master data (party country), falling back to the tenant's zone.
"""

from __future__ import annotations

from collections.abc import Callable
from datetime import UTC, datetime, time, timedelta
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

# One representative business time zone per country. Countries spanning several zones use the
# zone of their main trade hub; a contact-level zone can refine this later.
COUNTRY_TIME_ZONES: dict[str, str] = {
    "AE": "Asia/Dubai",
    "AR": "America/Argentina/Buenos_Aires",
    "AT": "Europe/Vienna",
    "AU": "Australia/Sydney",
    "BD": "Asia/Dhaka",
    "BE": "Europe/Brussels",
    "BR": "America/Sao_Paulo",
    "CA": "America/Toronto",
    "CH": "Europe/Zurich",
    "CL": "America/Santiago",
    "CN": "Asia/Shanghai",
    "CO": "America/Bogota",
    "CZ": "Europe/Prague",
    "DE": "Europe/Berlin",
    "DK": "Europe/Copenhagen",
    "EG": "Africa/Cairo",
    "ES": "Europe/Madrid",
    "FI": "Europe/Helsinki",
    "FR": "Europe/Paris",
    "GB": "Europe/London",
    "GR": "Europe/Athens",
    "HK": "Asia/Hong_Kong",
    "ID": "Asia/Jakarta",
    "IE": "Europe/Dublin",
    "IL": "Asia/Jerusalem",
    "IN": "Asia/Kolkata",
    "IT": "Europe/Rome",
    "JP": "Asia/Tokyo",
    "KE": "Africa/Nairobi",
    "KR": "Asia/Seoul",
    "LK": "Asia/Colombo",
    "MA": "Africa/Casablanca",
    "MX": "America/Mexico_City",
    "MY": "Asia/Kuala_Lumpur",
    "NG": "Africa/Lagos",
    "NL": "Europe/Amsterdam",
    "NO": "Europe/Oslo",
    "NZ": "Pacific/Auckland",
    "OM": "Asia/Muscat",
    "PH": "Asia/Manila",
    "PK": "Asia/Karachi",
    "PL": "Europe/Warsaw",
    "PT": "Europe/Lisbon",
    "QA": "Asia/Qatar",
    "RO": "Europe/Bucharest",
    "RU": "Europe/Moscow",
    "SA": "Asia/Riyadh",
    "SE": "Europe/Stockholm",
    "SG": "Asia/Singapore",
    "TH": "Asia/Bangkok",
    "TR": "Europe/Istanbul",
    "TW": "Asia/Taipei",
    "US": "America/New_York",
    "VN": "Asia/Ho_Chi_Minh",
    "ZA": "Africa/Johannesburg",
}


def _zone(name: str) -> ZoneInfo | None:
    try:
        return ZoneInfo(name)
    except (ZoneInfoNotFoundError, ValueError):
        return None


def recipient_time_zone(country: str | None, fallback: str) -> str:
    """The zone to apply quiet hours in. Unknown country -> the tenant's zone -> UTC."""
    if country and (zone := COUNTRY_TIME_ZONES.get(country.upper())) and _zone(zone):
        return zone
    return fallback if _zone(fallback) is not None else "UTC"


def _in_window(local: time, start: time, end: time) -> bool:
    if start == end:
        return False
    if start < end:
        return start <= local < end
    return local >= start or local < end  # crosses midnight


def quiet_hours_end(now: datetime, tz_name: str, start: time, end: time) -> datetime | None:
    """None when `now` is outside quiet hours in `tz_name`; otherwise the UTC moment they end."""
    if now.tzinfo is None:
        raise ValueError("now must be timezone-aware")
    zone = _zone(tz_name) or ZoneInfo("UTC")
    local = now.astimezone(zone)
    if not _in_window(local.timetz().replace(tzinfo=None), start, end):
        return None
    candidate_day = local.date()
    if start > end and local.time() >= start:
        candidate_day += timedelta(days=1)
    # Combine as wall-clock time in the zone; fold=0 picks the first occurrence across DST.
    resume = datetime.combine(candidate_day, end, tzinfo=zone)
    resume_utc = resume.astimezone(UTC)
    if resume_utc <= now:  # a DST gap can put the wall-clock end before now
        resume_utc = now + timedelta(minutes=1)
    return resume_utc


def backoff_delay(
    attempt: int, *, base_s: float, cap_s: float, rand: Callable[[], float]
) -> timedelta:
    """Exponential backoff with "equal jitter": half the step is fixed, half is random.

    `attempt` counts from 1. `rand` returns a float in [0, 1).
    """
    if attempt < 1:
        raise ValueError("attempt counts from 1")
    step = min(cap_s, base_s * (2 ** min(attempt - 1, 32)))
    return timedelta(seconds=step / 2 + (step / 2) * rand())

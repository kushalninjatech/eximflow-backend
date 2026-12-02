"""AI usage meters and allowances (ADR 0214, ADR 0210 §9): what is counted, in which unit, and the
pure arithmetic of periods, overage and allowance state.

Pure. Meters, not prices: the nine meters below are recorded per workspace; what a unit costs the
customer is the owner's decision (ADR 0210 §14). Usage is exact `Decimal` (NUMERIC(18,4)), never
float. A usage period is a calendar month in the workspace's time zone, stamped on each event when
it is recorded, so a later time-zone change never moves past usage between months.
"""

from __future__ import annotations

import hashlib
import re
import uuid
from collections.abc import Iterable
from dataclasses import dataclass
from datetime import UTC, date, datetime
from decimal import ROUND_CEILING, ROUND_FLOOR, Decimal
from enum import StrEnum
from typing import Final
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

ZERO: Final = Decimal(0)
ONE: Final = Decimal(1)
# The owner is told once a meter passes this share of its allowance in a period.
WARN_RATIO: Final = Decimal("0.8")
QUANTITY_PLACES: Final = Decimal("0.0001")  # NUMERIC(18,4)
MAX_QUANTITY: Final = Decimal("100000000000000")  # 10^14, inside NUMERIC(18,4)
TENTHS: Final = Decimal("0.1")


class Meter(StrEnum):
    """The nine AI meters (ADR 0210 §9). Mirrored by CHECK constraints (migration 0123)."""

    # An extraction run finishes a page (succeeded or needs review).
    DOCUMENT_PAGES_READ = "document_pages_read"
    # A Smart inbox card is written (not deferred).
    MESSAGES_ANALYSED = "messages_analysed"
    # "Draft with AI" returns a form, or an AI-worded message or document is proposed (AG2).
    AI_DRAFTS = "ai_drafts"
    # An automatic approval is dispatched (after its undo window, so not undone).
    AUTONOMOUS_ACTIONS = "autonomous_actions"
    # A Purser turn completes (web, WhatsApp or MCP).
    ASSISTANT_QUESTIONS = "assistant_questions"
    # A transcription succeeds, in minutes to 0.1 (AG3).
    VOICE_MINUTES = "voice_minutes"
    # A record had a desk case open for at least one day in the month (AG2).
    AI_MANAGED_RECORDS = "ai_managed_records"
    # An MCP tool call is served or an A2A task is handled (AG4).
    EXTERNAL_AGENT_CALLS = "external_agent_calls"
    # Live tracking applied carrier data to a container in the month.
    TRACKED_CONTAINERS = "tracked_containers"


class MeterUnit(StrEnum):
    PAGE = "page"
    MESSAGE = "message"
    DRAFT = "draft"
    ACTION = "action"
    QUESTION = "question"
    MINUTE = "minute"
    RECORD_MONTH = "record_month"
    CALL = "call"
    CONTAINER_MONTH = "container_month"


class AllowanceBehaviour(StrEnum):
    """What happens at 100% of an allowance (the workspace chooses; default `pause`)."""

    # The meter's AI features stop (reason `allowance_exhausted`); manual twins carry on.
    PAUSE = "pause"
    # Usage carries on and the part beyond the allowance is recorded as overage.
    CONTINUE = "continue"


class AllowanceStatus(StrEnum):
    NO_ALLOWANCE = "no_allowance"
    WITHIN = "within"
    WARNING = "warning"
    EXHAUSTED = "exhausted"


@dataclass(frozen=True, slots=True)
class MeterSpec:
    meter: Meter
    unit: MeterUnit
    # The smallest step a quantity may take (1 for counts, 0.1 for minutes).
    quantum: Decimal
    # Feature keys (ADR 0080) an exhausted `pause` allowance on this meter stops. Keys of features
    # later waves add (desks, voice notes, external agents) take effect once those keys exist.
    pauses: tuple[str, ...]
    # Wired in this wave; the others have stub emitters that AG2-AG4 call.
    emitted: bool


METERS: Final[dict[Meter, MeterSpec]] = {
    spec.meter: spec
    for spec in (
        MeterSpec(Meter.DOCUMENT_PAGES_READ, MeterUnit.PAGE, ONE, ("document_reading",), True),
        MeterSpec(Meter.MESSAGES_ANALYSED, MeterUnit.MESSAGE, ONE, ("smart_inbox",), True),
        MeterSpec(
            Meter.AI_DRAFTS, MeterUnit.DRAFT, ONE, ("document_drafting", "form_drafts"), False
        ),
        # Automatic actions have no feature of their own: while paused, an action that would
        # have run on its own waits in Approvals for a person (route `allowance_exhausted`).
        MeterSpec(Meter.AUTONOMOUS_ACTIONS, MeterUnit.ACTION, ONE, (), True),
        MeterSpec(Meter.ASSISTANT_QUESTIONS, MeterUnit.QUESTION, ONE, ("purser",), True),
        MeterSpec(Meter.VOICE_MINUTES, MeterUnit.MINUTE, TENTHS, ("voice_notes",), False),
        MeterSpec(
            Meter.AI_MANAGED_RECORDS,
            MeterUnit.RECORD_MONTH,
            ONE,
            ("documentation_desk", "logistics_desk", "collections_desk", "sales_desk"),
            False,
        ),
        MeterSpec(Meter.EXTERNAL_AGENT_CALLS, MeterUnit.CALL, ONE, ("external_agents",), False),
        MeterSpec(
            Meter.TRACKED_CONTAINERS, MeterUnit.CONTAINER_MONTH, ONE, ("live_tracking",), True
        ),
    )
}


def meters_pausing(feature: str) -> tuple[Meter, ...]:
    """The meters whose exhausted `pause` allowance stops this feature."""
    return tuple(m for m, spec in METERS.items() if feature in spec.pauses)


def features_paused_by(meters: Iterable[Meter]) -> frozenset[str]:
    return frozenset(key for m in meters for key in METERS[m].pauses)


# ---------------------------------------------------------------- quantities


def normalize_quantity(meter: Meter, quantity: Decimal | int) -> Decimal:
    """The quantity as an exact NUMERIC(18,4) value; refuses zero, negatives, floats and values
    finer than the meter's step (a caller rounding wrongly is a bug, not something to hide)."""
    if isinstance(quantity, bool) or not isinstance(quantity, Decimal | int):
        raise TypeError(f"usage quantities are Decimal or int, got {type(quantity).__name__}")
    value = Decimal(quantity)
    if not value.is_finite() or value <= ZERO:
        raise ValueError(f"usage quantity must be positive, got {value}")
    if value > MAX_QUANTITY:
        raise ValueError(f"usage quantity {value} is out of range")
    quantum = METERS[meter].quantum
    if value % quantum != ZERO:
        raise ValueError(f"{meter} counts in steps of {quantum}, got {value}")
    return value.quantize(QUANTITY_PLACES)


def minutes_from_seconds(seconds: Decimal | int) -> Decimal:
    """Voice minutes from a duration, rounded up to the next 0.1 minute (never under-counts)."""
    value = Decimal(seconds)
    if not value.is_finite() or value <= ZERO:
        raise ValueError(f"a duration must be positive, got {value}")
    return (value / Decimal(60) / TENTHS).to_integral_value(rounding=ROUND_CEILING) * TENTHS


def overage_for(before: Decimal, quantity: Decimal, included: Decimal | None) -> Decimal:
    """The part of `quantity` beyond the allowance, given what the period had used `before`."""
    if included is None:
        return ZERO
    beyond = before + quantity - included
    return max(ZERO, min(quantity, beyond))


def allowance_status(used: Decimal, included: Decimal | None) -> AllowanceStatus:
    if included is None:
        return AllowanceStatus.NO_ALLOWANCE
    if used >= included:
        return AllowanceStatus.EXHAUSTED
    if used >= included * WARN_RATIO:
        return AllowanceStatus.WARNING
    return AllowanceStatus.WITHIN


def is_paused(used: Decimal, included: Decimal | None, behaviour: AllowanceBehaviour) -> bool:
    """A meter stops its features once the period's usage reaches a `pause` allowance (an
    allowance of zero stops them before any use)."""
    return behaviour is AllowanceBehaviour.PAUSE and included is not None and used >= included


def percent_used(used: Decimal, included: Decimal | None) -> int | None:
    """Whole percent, rounded down (the screen never shows 100% before it is reached)."""
    if included is None:
        return None
    if included == ZERO:
        return 100
    return int((used * 100 / included).to_integral_value(rounding=ROUND_FLOOR))


# ---------------------------------------------------------------- periods


def zone(name: str | None) -> ZoneInfo:
    """The workspace's zone; an unknown or empty name falls back to UTC."""
    try:
        return ZoneInfo(name or "UTC")
    except (ZoneInfoNotFoundError, ValueError):
        return ZoneInfo("UTC")


def period_of(at: datetime, tz: str | None) -> date:
    """The usage period (first day of the local calendar month) an instant falls in."""
    if at.tzinfo is None:
        raise ValueError("usage times must be timezone-aware")
    local = at.astimezone(zone(tz))
    return date(local.year, local.month, 1)


def shift_period(period: date, months: int) -> date:
    index = period.year * 12 + (period.month - 1) + months
    return date(index // 12, index % 12 + 1, 1)


def period_bounds(period: date, tz: str | None) -> tuple[datetime, datetime]:
    """[start, end) of a period as UTC instants (local midnights of the 1st)."""
    z = zone(tz)
    start = datetime(period.year, period.month, 1, tzinfo=z)
    nxt = shift_period(period, 1)
    end = datetime(nxt.year, nxt.month, 1, tzinfo=z)
    return start.astimezone(UTC), end.astimezone(UTC)


def candidate_periods(at: datetime) -> tuple[date, date, date]:
    """Every period `at` can fall in for some time zone (UTC-12 to UTC+14 spans at most the
    UTC month and its neighbours)."""
    utc = period_of(at, "UTC")
    return shift_period(utc, -1), utc, shift_period(utc, 1)


_PERIOD = re.compile(r"^(\d{4})-(\d{2})$")


def parse_period(text: str) -> date:
    """`2027-01` -> date(2027, 1, 1)."""
    m = _PERIOD.fullmatch(text.strip())
    if m is None or not 1 <= int(m.group(2)) <= 12 or int(m.group(1)) < 2000:
        raise ValueError(f"a period looks like 2027-01, got {text[:20]!r}")
    return date(int(m.group(1)), int(m.group(2)), 1)


def format_period(period: date) -> str:
    return f"{period.year:04d}-{period.month:02d}"


# ---------------------------------------------------------------- idempotency keys

_PART = re.compile(r"^[A-Za-z0-9_.\-]{1,64}$")
KEY_MAX = 200


def usage_key(meter: Meter, *parts: uuid.UUID | date | int | str) -> str:
    """`<meter>:<part>:<part>…` from ids only. A redelivered task builds the same key, so it is
    counted once; free text never goes into a key (use `opaque` for natural identifiers)."""
    if not parts:
        raise ValueError("a usage key needs at least one part")
    out: list[str] = [meter.value]
    for part in parts:
        if isinstance(part, bool):
            raise TypeError("booleans are not key parts")
        if isinstance(part, uuid.UUID):
            out.append(str(part))
        elif isinstance(part, date):
            out.append(format_period(part) if part.day == 1 else part.isoformat())
        elif isinstance(part, int):
            out.append(str(part))
        elif isinstance(part, str) and _PART.fullmatch(part):
            out.append(part)
        else:
            raise ValueError(f"unsafe usage key part: {str(part)[:20]!r}")
    key = ":".join(out)
    if len(key) > KEY_MAX:
        raise ValueError("usage key is too long")
    return key


def key_meter(key: str) -> Meter | None:
    """The meter a key was built for (keys are `<meter>:<part>…`)."""
    head, sep, rest = key.partition(":")
    if not sep or not rest:
        return None
    return Meter(head) if head in Meter._value2member_map_ else None


def opaque(value: str) -> str:
    """A stable, non-reversible token for a natural identifier (a container number) in a key."""
    return hashlib.sha256(value.strip().upper().encode()).hexdigest()[:24]

"""What a bridge outcome does to a sync item, and Tally's errors in words people act on
(ADR 0116). Pure.

Tally answers an import with counters and `LINEERROR` lines (help.tallysolutions.com/sample-xml/).
Only "Voucher totals do not match!" is documented verbatim; the other patterns below follow the
messages Tally is known to print and are TODO(verify) against a real Tally Prime: an unmatched
line keeps Tally's own words ("Tally refused this: …"), so nothing is hidden.
"""

from __future__ import annotations

import re
import secrets
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any

from app.core import copy
from app.core.delivery import backoff_delay
from app.core.tally_constants import ItemOutcome, SyncKind, TallySyncStatus

MAX_ATTEMPTS = 8
BACKOFF_BASE_S = 30.0
BACKOFF_CAP_S = 3600.0
DETAIL_LINES = 10
DETAIL_CHARS = 300
_random: Callable[[], float] = secrets.SystemRandom().random

# Straight or typographic quotes around a name (escaped: the characters look alike).
_Q = "\"'\u201c\u201d\u2018\u2019"
_QUOTED = rf"[{_Q}]?(?P<name>[^{_Q}]+?)[{_Q}]?"
_PATTERNS: tuple[tuple[re.Pattern[str], str], ...] = (
    (re.compile(r"voucher totals do not match", re.IGNORECASE), "totals_mismatch"),
    (
        re.compile(rf"voucher\s*type\s+{_QUOTED}\s+does\s+not\s+exist", re.IGNORECASE),
        "voucher_type_missing",
    ),
    (re.compile(rf"ledger\s+{_QUOTED}\s+does\s+not\s+exist", re.IGNORECASE), "ledger_missing"),
    (re.compile(r"already\s+exists|duplicate\s+entry", re.IGNORECASE), "duplicate_ledger"),
    (
        re.compile(
            r"(could\s+not|cannot|unable\s+to)\s+(find|load|open)\s+company|company\s+"
            r"(is\s+)?not\s+(open|loaded)",
            re.IGNORECASE,
        ),
        "company_not_open",
    ),
)


@dataclass(frozen=True)
class Reading:
    code: str
    message: str


def _trim(text: str) -> str:
    return " ".join(text.split())[:DETAIL_CHARS]


def read_rejection(line_errors: list[str], message: str | None) -> Reading:
    """The first recognisable reason among Tally's lines, else its own first words."""
    lines = [_trim(e) for e in line_errors if e and e.strip()]
    if message and message.strip():
        lines.append(_trim(message))
    for line in lines:
        for pattern, code in _PATTERNS:
            found = pattern.search(line)
            if found is None:
                continue
            params: dict[str, str] = {}
            if "name" in pattern.groupindex:
                params["name"] = found.group("name").strip()
            if code == "totals_mismatch":
                params["detail"] = line
            return Reading(code, copy.TALLY_SYNC_ERRORS[code].format(**params))
    detail = lines[0] if lines else "no reason given"
    return Reading("tally_rejected", copy.TALLY_SYNC_ERRORS["tally_rejected"].format(detail=detail))


@dataclass(frozen=True)
class Transition:
    """The item's next state after one reported outcome."""

    status: TallySyncStatus
    error_code: str | None = None
    error_message: str | None = None
    next_attempt_at: datetime | None = None
    detail: dict[str, Any] = field(default_factory=dict)


def what(kind: SyncKind, ref: str | None) -> str:
    label = copy.TALLY_SYNC_KIND_LABELS[kind.value].lower()
    return f"{label} {ref}" if ref else label


def transition(
    outcome: ItemOutcome,
    *,
    kind: SyncKind,
    ref: str | None,
    attempts: int,
    now: datetime,
    line_errors: list[str],
    message: str | None,
    counters: dict[str, int] | None,
    rand: Callable[[], float] = _random,
) -> Transition:
    """Success is final; a rejection waits for a person (sending the same thing again gets the
    same answer); a Tally that couldn't be reached is retried with backoff, then fails; an item
    whose outcome is unknown is never re-sent by itself."""
    detail: dict[str, Any] = {}
    if line_errors:
        detail["line_errors"] = [_trim(e) for e in line_errors[:DETAIL_LINES]]
    if message:
        detail["message"] = _trim(message)
    if counters:
        detail["counters"] = counters
    match outcome:
        case ItemOutcome.CREATED | ItemOutcome.ALTERED | ItemOutcome.CANCELLED:
            return Transition(TallySyncStatus.SUCCEEDED, detail=detail)
        case ItemOutcome.EXPORTED:
            return Transition(TallySyncStatus.SUCCEEDED, detail=detail)
        case ItemOutcome.REJECTED:
            reading = read_rejection(line_errors, message)
            return Transition(TallySyncStatus.FAILED, reading.code, reading.message, detail=detail)
        case ItemOutcome.IN_DOUBT:
            return Transition(
                TallySyncStatus.NEEDS_ATTENTION,
                "in_doubt",
                copy.TALLY_SYNC_ERRORS["in_doubt"].format(what=what(kind, ref)),
                detail=detail,
            )
        case ItemOutcome.UNREACHABLE:
            if attempts >= MAX_ATTEMPTS:
                return Transition(
                    TallySyncStatus.FAILED,
                    "tally_unreachable",
                    copy.TALLY_SYNC_ERRORS["tally_unreachable"].format(attempts=attempts),
                    detail=detail,
                )
            delay = backoff_delay(
                max(attempts, 1), base_s=BACKOFF_BASE_S, cap_s=BACKOFF_CAP_S, rand=rand
            )
            return Transition(
                TallySyncStatus.PENDING,
                "tally_unreachable",
                None,
                next_attempt_at=now + delay,
                detail=detail,
            )


def lease_expired(attempts: int, now: datetime) -> Transition:
    """A lease ran out without a result: back to the queue (the bridge's job log answers a
    re-leased item without posting it twice), or failed after every attempt."""
    if attempts >= MAX_ATTEMPTS:
        return Transition(
            TallySyncStatus.FAILED,
            "lease_expired",
            copy.TALLY_SYNC_ERRORS["lease_expired"].format(attempts=attempts),
        )
    return Transition(TallySyncStatus.PENDING, next_attempt_at=now)

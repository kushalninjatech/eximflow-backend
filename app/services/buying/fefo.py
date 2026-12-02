"""First expired, first out (ADR 0140 §5), pure and deterministic.

Candidates are ordered by expiry date (lots without one last), then manufacture date (none last),
then when the lot was received, its reference and its id, so two calls with the same stock always
suggest the same lots. Held, expired and too-short-dated lots are skipped with a reason; each
remaining lot gives what it has free until the quantity is covered.
"""

from __future__ import annotations

import uuid
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import date, datetime
from decimal import Decimal
from enum import StrEnum

_LAST = date.max


class SkipReason(StrEnum):
    ON_HOLD = "on_hold"
    EXPIRED = "expired"
    EXPIRES_TOO_SOON = "expires_too_soon"
    NOTHING_FREE = "nothing_free"


@dataclass(frozen=True, slots=True)
class FefoCandidate:
    lot_id: uuid.UUID
    ref: str
    expires_on: date | None
    manufactured_on: date | None
    received_at: datetime
    # Free quantity in the lot's unit (on hand - allocated).
    free: Decimal
    held: bool = False


@dataclass(frozen=True, slots=True)
class FefoPick:
    lot_id: uuid.UUID
    ref: str
    quantity: Decimal


@dataclass(frozen=True, slots=True)
class FefoSkip:
    lot_id: uuid.UUID
    ref: str
    reason: SkipReason


@dataclass(frozen=True, slots=True)
class FefoPlan:
    picks: tuple[FefoPick, ...]
    skipped: tuple[FefoSkip, ...]
    covered: Decimal
    shortfall: Decimal


def fefo_key(c: FefoCandidate) -> tuple[date, date, datetime, str, str]:
    return (
        c.expires_on or _LAST,
        c.manufactured_on or _LAST,
        c.received_at,
        c.ref,
        str(c.lot_id),
    )


def plan_fefo(
    candidates: Sequence[FefoCandidate],
    quantity: Decimal,
    *,
    today: date,
    min_expiry: date | None = None,
) -> FefoPlan:
    """Which lots to take `quantity` (in the lots' unit) from, oldest expiry first."""
    if quantity <= 0:
        raise ValueError("quantity must be positive")
    remaining = quantity
    picks: list[FefoPick] = []
    skipped: list[FefoSkip] = []
    for c in sorted(candidates, key=fefo_key):
        reason = _skip(c, today=today, min_expiry=min_expiry)
        if reason is not None:
            skipped.append(FefoSkip(c.lot_id, c.ref, reason))
            continue
        if remaining <= 0:
            continue
        take = min(c.free, remaining)
        picks.append(FefoPick(c.lot_id, c.ref, take))
        remaining -= take
    return FefoPlan(
        picks=tuple(picks),
        skipped=tuple(skipped),
        covered=quantity - remaining,
        shortfall=remaining,
    )


def _skip(c: FefoCandidate, *, today: date, min_expiry: date | None) -> SkipReason | None:
    if c.held:
        return SkipReason.ON_HOLD
    if c.expires_on is not None and today > c.expires_on:
        return SkipReason.EXPIRED
    if min_expiry is not None and c.expires_on is not None and c.expires_on < min_expiry:
        return SkipReason.EXPIRES_TOO_SOON
    if c.free <= 0:
        return SkipReason.NOTHING_FREE
    return None

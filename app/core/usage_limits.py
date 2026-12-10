"""Usage limits an operator sets from `/ops` (#717, ADR 0763): a monthly cap on each of the nine
AI meters, plus a seat cap (members per workspace).

Pure: no I/O. Owner decision (2026-12-09): **no cap by default**, never block a user by default.
A cap has a mode: `alert_only` (the default once a cap is set: usage carries on and the owner is
told at 80% and 100%) or `pause` (the meter's AI features pause at the cap; manual work carries
on). A **platform default** (one `platform_settings` row, key `usage_limits`; no row, or no entry
for a key, = unlimited) and a **per-workspace override** (`workspace_usage_limits`). The effective
value of a key is the workspace override if it has one, else the platform default
(`effective_limit`, the same style as the credit policy, ADR 0760).
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from decimal import Decimal, InvalidOperation
from enum import StrEnum
from typing import Any, Final, Literal

from app.core.ai_usage import METERS, ZERO, AllowanceBehaviour, Meter

USAGE_LIMITS_KEY: Final = "usage_limits"
SEATS: Final = "seats"
# The nine meters, then seats.
LIMIT_KEYS: Final[tuple[str, ...]] = (*(m.value for m in Meter), SEATS)
# Typo guards, never business limits.
MAX_METER_LIMIT: Final = Decimal(1_000_000)
MAX_SEAT_LIMIT: Final = Decimal(100_000)
Source = Literal["workspace", "plan", "platform"]


class LimitMode(StrEnum):
    # Usage carries on; the owner is told at 80% and 100% (seats: the operator and owner are told).
    ALERT_ONLY = "alert_only"
    # The meter's AI features pause at the cap (seats: a new invite or member is refused).
    PAUSE = "pause"


@dataclass(frozen=True, slots=True)
class UsageLimit:
    """`limit` None = unlimited."""

    limit: Decimal | None
    mode: LimitMode = LimitMode.ALERT_ONLY


@dataclass(frozen=True, slots=True)
class EffectiveLimit:
    limit: UsageLimit
    source: Source


UNLIMITED: Final = UsageLimit(None)


@dataclass(frozen=True, slots=True)
class EffectiveAllowance:
    """A meter's cap as it applies to a workspace. `locked`: EximFlow set it (an override or the
    platform default), so the workspace cannot change what happens at the cap."""

    included: Decimal | None
    behaviour: AllowanceBehaviour
    locked: bool
    # workspace (operator override), plan (the allowance row), platform (default) or none.
    source: str


def resolve_allowance(
    plan_included: Decimal | None,
    own_behaviour: AllowanceBehaviour | None,
    override: UsageLimit | None,
    default: UsageLimit | None,
) -> EffectiveAllowance:
    """One meter's cap, in order: an operator override of this workspace (locked while capped), a
    cap in the allowance row (a plan, ADR 0214), the platform default cap (locked), else none.
    `alert_only` is `continue`, `pause` is `pause`. A workspace's own choice (`set_behaviour`)
    only counts for a plan cap: a cap EximFlow set carries EximFlow's mode."""
    own = own_behaviour if own_behaviour is not None else AllowanceBehaviour.PAUSE
    if override is not None:
        return EffectiveAllowance(
            override.limit,
            allowance_behaviour(override.mode),
            override.limit is not None,
            "workspace",
        )
    if plan_included is not None:
        return EffectiveAllowance(plan_included, own, False, "plan")
    if default is not None and default.limit is not None:
        return EffectiveAllowance(
            default.limit, allowance_behaviour(default.mode), True, "platform"
        )
    return EffectiveAllowance(None, own, False, "none")


def is_seats(key: str) -> bool:
    return key == SEATS


def step_for(key: str) -> Decimal:
    """The smallest step a limit on this key may take (0.1 for voice minutes, whole otherwise)."""
    return METERS[Meter(key)].quantum if key != SEATS else Decimal(1)


def max_for(key: str) -> Decimal:
    return MAX_SEAT_LIMIT if key == SEATS else MAX_METER_LIMIT


def limit_error(key: str, value: Decimal) -> str | None:
    """Why `value` is not a valid limit on `key` (None when it is)."""
    if key not in LIMIT_KEYS:
        return "unknown_limit"
    if not value.is_finite() or value < ZERO or value > max_for(key):
        return "out_of_range"
    if value % step_for(key) != ZERO:
        return "bad_step"
    return None


def allowance_behaviour(mode: LimitMode) -> AllowanceBehaviour:
    """How a mode maps onto the allowance machinery (ADR 0214)."""
    return AllowanceBehaviour.PAUSE if mode is LimitMode.PAUSE else AllowanceBehaviour.CONTINUE


def effective_limit(override: UsageLimit | None, default: UsageLimit | None) -> EffectiveLimit:
    """The workspace's override when it has one, else the platform default, else unlimited."""
    if override is not None:
        return EffectiveLimit(override, "workspace")
    return EffectiveLimit(default if default is not None else UNLIMITED, "platform")


# ---------------------------------------------------------------- the stored default


def _decimal(value: object) -> Decimal | None:
    if isinstance(value, bool) or not isinstance(value, str | int):
        return None
    try:
        parsed = Decimal(value)
    except (InvalidOperation, ValueError):
        return None
    return parsed if parsed.is_finite() else None


def defaults_from_setting(value: Mapping[str, Any] | None) -> dict[str, UsageLimit]:
    """The platform defaults: `{"limits": {"<key>": {"limit": "300", "mode": "pause"}}}`. A key
    without a valid entry is unlimited (a stored value we cannot read never blocks anyone)."""
    out: dict[str, UsageLimit] = {}
    raw = value.get("limits") if value is not None else None
    if not isinstance(raw, Mapping):
        return out
    for key, item in raw.items():
        if key not in LIMIT_KEYS or not isinstance(item, Mapping):
            continue
        limit = _decimal(item.get("limit"))
        if limit is None or limit_error(key, limit) is not None:
            continue
        mode = item.get("mode")
        out[key] = UsageLimit(
            # At the scale of the allowance and override columns (Numeric(18, 4)), so a default
            # reads back like a stored cap ("300.0000") wherever it shows.
            limit.quantize(Decimal("0.0001")),
            LimitMode(mode)
            if isinstance(mode, str) and mode in LimitMode._value2member_map_
            else LimitMode.ALERT_ONLY,
        )
    return out


def number_text(value: Decimal) -> str:
    """No trailing zeros, never exponent notation."""
    return format(value.normalize(), "f")


def defaults_to_setting(defaults: Mapping[str, UsageLimit]) -> dict[str, Any]:
    """Only capped keys are stored; the rest are unlimited."""
    return {
        "limits": {
            key: {"limit": number_text(item.limit), "mode": item.mode.value}
            for key in LIMIT_KEYS
            if (item := defaults.get(key)) is not None and item.limit is not None
        }
    }


def limit_to_dict(item: UsageLimit | None) -> dict[str, str | None] | None:
    if item is None:
        return None
    return {
        "limit": number_text(item.limit) if item.limit is not None else None,
        "mode": item.mode.value,
    }

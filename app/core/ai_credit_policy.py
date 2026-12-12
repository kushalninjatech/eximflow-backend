"""The AI credit policy (#741, ADR 0760): every credit limit is an operator setting, never a
constant. Pure: no I/O (it only logs a stored default it cannot read).

A **platform default** (one `platform_settings` row, key `ai_credit_policy`; no row = the code
defaults below) and a **per-workspace override** (`ai_credit_policy_overrides`, every field
nullable = inherit). `effective_policy` is the only place the effective numbers come from:
`effective.x = override.x if override.x is not None else defaults.x`.

Defaults are generous and never block anyone (owner, 2026-12-09): 1,500 credits a month, no
roll-over, AI keeps working at 0 (`continue_and_alert`), runaway cap 5x the grant, low line 20%.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from decimal import Decimal, InvalidOperation
from enum import StrEnum
from typing import Any, Final, Literal

from app.core.ai_credits import CREDIT_PLACES, LOW_RATIO, MAX_CREDIT, ZERO
from app.core.logging import get_logger

log = get_logger("ai_credit_policy")


class AtZeroMode(StrEnum):
    # AI keeps working; usage past 0 is unfunded; the owner is alerted (#709).
    CONTINUE_AND_ALERT = "continue_and_alert"
    # AI pauses at 0 (409 ai_feature_disabled, reason credits_exhausted, #709).
    PAUSE = "pause"


CREDIT_POLICY_KEY: Final = "ai_credit_policy"
MAX_RUNAWAY_MULTIPLE: Final = Decimal(1000)
MIN_RUNAWAY_MULTIPLE: Final = Decimal(1)
MULTIPLE_PLACES: Final = Decimal("0.01")
RATIO_PLACES: Final = Decimal("0.0001")
Source = Literal["workspace", "platform"]


@dataclass(frozen=True)
class CreditPolicy:
    # 0..MAX_CREDIT, <= 4 places; 0 = no monthly grant (#707 skips with "no_grant").
    monthly_grant: Decimal
    # The unused balance carries into the next cycle instead of lapsing.
    rollover: bool
    at_zero: AtZeroMode
    # 1..1000, <= 2 places.
    runaway_multiple: Decimal
    # 0 <= x < 1, <= 4 places; 0 = never "low".
    low_ratio: Decimal

    @property
    def pauses_at_zero(self) -> bool:
        """AI pauses when the balance reaches 0 (#710's `CreditStatusRead.pauses_at_zero`)."""
        return self.at_zero is AtZeroMode.PAUSE


@dataclass(frozen=True)
class CreditPolicyOverride:
    """One workspace's override: every field None = inherit the platform default."""

    monthly_grant: Decimal | None = None
    rollover: bool | None = None
    at_zero: AtZeroMode | None = None
    runaway_multiple: Decimal | None = None
    low_ratio: Decimal | None = None


DEFAULT_CREDIT_POLICY: Final = CreditPolicy(
    monthly_grant=Decimal(1500),
    rollover=False,
    at_zero=AtZeroMode.CONTINUE_AND_ALERT,
    runaway_multiple=Decimal(5),
    low_ratio=LOW_RATIO,
)
POLICY_FIELDS: Final = ("monthly_grant", "rollover", "at_zero", "runaway_multiple", "low_ratio")


def effective_policy(defaults: CreditPolicy, override: CreditPolicyOverride | None) -> CreditPolicy:
    """Per field: the override's value when it has one, else the default's."""
    if override is None:
        return defaults
    return CreditPolicy(
        monthly_grant=_pick(override.monthly_grant, defaults.monthly_grant),
        rollover=_pick(override.rollover, defaults.rollover),
        at_zero=_pick(override.at_zero, defaults.at_zero),
        runaway_multiple=_pick(override.runaway_multiple, defaults.runaway_multiple),
        low_ratio=_pick(override.low_ratio, defaults.low_ratio),
    )


def _pick[T](value: T | None, default: T) -> T:
    return value if value is not None else default


def policy_sources(override: CreditPolicyOverride | None) -> dict[str, Source]:
    """Where each effective field comes from, one entry per `POLICY_FIELDS`."""
    return {
        field: "workspace"
        if override is not None and getattr(override, field) is not None
        else "platform"
        for field in POLICY_FIELDS
    }


# ---------------------------------------------------------------- field validation


def _decimal(value: object) -> Decimal | None:
    """A decimal from a JSON string or integer; never from a float or a bool."""
    if isinstance(value, bool) or not isinstance(value, str | int):
        return None
    try:
        parsed = Decimal(value)
    except (InvalidOperation, ValueError):
        return None
    return parsed if parsed.is_finite() else None


def _places_ok(value: Decimal, places: Decimal) -> bool:
    return value == value.quantize(places)


def valid_grant(value: object) -> Decimal | None:
    d = _decimal(value)
    if d is None or not (ZERO <= d <= MAX_CREDIT) or not _places_ok(d, CREDIT_PLACES):
        return None
    return d


def valid_multiple(value: object) -> Decimal | None:
    d = _decimal(value)
    if (
        d is None
        or not (MIN_RUNAWAY_MULTIPLE <= d <= MAX_RUNAWAY_MULTIPLE)
        or not _places_ok(d, MULTIPLE_PLACES)
    ):
        return None
    return d


def valid_ratio(value: object) -> Decimal | None:
    d = _decimal(value)
    if d is None or not (ZERO <= d < 1) or not _places_ok(d, RATIO_PLACES):
        return None
    return d


def valid_at_zero(value: object) -> AtZeroMode | None:
    if not isinstance(value, str):
        return None
    try:
        return AtZeroMode(value)
    except ValueError:
        return None


def valid_bool(value: object) -> bool | None:
    return value if isinstance(value, bool) else None


_VALIDATORS: Final = {
    "monthly_grant": valid_grant,
    "rollover": valid_bool,
    "at_zero": valid_at_zero,
    "runaway_multiple": valid_multiple,
    "low_ratio": valid_ratio,
}


def policy_from_setting(value: Mapping[str, Any] | None) -> CreditPolicy:
    """The stored platform default as a policy. No row = `DEFAULT_CREDIT_POLICY`; a missing or
    invalid field falls back to the code default for that field alone (logged, never an error)."""
    if value is None:
        return DEFAULT_CREDIT_POLICY
    fields: dict[str, Any] = {}
    for field in POLICY_FIELDS:
        parsed = _VALIDATORS[field](value.get(field))
        if parsed is None:
            log.warning("credit_policy_invalid_setting", field=field)
            parsed = getattr(DEFAULT_CREDIT_POLICY, field)
        fields[field] = parsed
    return CreditPolicy(**fields)


def _amount(value: Decimal) -> str:
    """A decimal as a plain string: no exponent, no trailing zeros."""
    return format(value.normalize(), "f")


def policy_to_setting(policy: CreditPolicy) -> dict[str, Any]:
    """The JSON stored in `platform_settings` (amounts as decimal strings)."""
    return {
        "monthly_grant": _amount(policy.monthly_grant),
        "rollover": policy.rollover,
        "at_zero": policy.at_zero.value,
        "runaway_multiple": _amount(policy.runaway_multiple),
        "low_ratio": _amount(policy.low_ratio),
    }


def override_to_dict(override: CreditPolicyOverride) -> dict[str, Any]:
    """An override for audit details: every field, None where it inherits."""
    return {
        "monthly_grant": _amount(override.monthly_grant)
        if override.monthly_grant is not None
        else None,
        "rollover": override.rollover,
        "at_zero": override.at_zero.value if override.at_zero is not None else None,
        "runaway_multiple": _amount(override.runaway_multiple)
        if override.runaway_multiple is not None
        else None,
        "low_ratio": _amount(override.low_ratio) if override.low_ratio is not None else None,
    }


# ---------------------------------------------------------------- the runaway cap


def runaway_cap(policy: CreditPolicy, cycle_credited: Decimal) -> Decimal | None:
    """`runaway_multiple x max(monthly_grant, cycle_credited)`; None when that base is 0 (no
    grant and nothing credited this cycle: nothing to multiply, so no cap)."""
    base = max(policy.monthly_grant, cycle_credited)
    if base <= ZERO:
        return None
    return policy.runaway_multiple * base


def over_cap(used_this_cycle: Decimal, policy: CreditPolicy, cycle_credited: Decimal) -> bool:
    """The cycle's usage (charged + unfunded) has reached the runaway cap; False without a cap."""
    cap = runaway_cap(policy, cycle_credited)
    return cap is not None and used_this_cycle >= cap

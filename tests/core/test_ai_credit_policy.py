"""The AI credit policy resolver, pure (#741, ADR 0760): per-field inheritance, the stored
default's per-field fallback, the runaway cap and the at-zero mode."""

from __future__ import annotations

from decimal import Decimal
from typing import Any

import pytest

from app.core.ai_credit_policy import (
    DEFAULT_CREDIT_POLICY,
    POLICY_FIELDS,
    AtZeroMode,
    CreditPolicy,
    CreditPolicyOverride,
    effective_policy,
    over_cap,
    policy_from_setting,
    policy_sources,
    policy_to_setting,
    runaway_cap,
)
from app.core.ai_credits import CreditState, credit_state

D = Decimal

PLATFORM = CreditPolicy(D(2000), False, AtZeroMode.CONTINUE_AND_ALERT, D(10), D("0.25"))


def test_defaults_are_the_owner_numbers() -> None:
    assert (
        CreditPolicy(D(1500), False, AtZeroMode.CONTINUE_AND_ALERT, D(5), D("0.2"))
        == DEFAULT_CREDIT_POLICY
    )
    assert POLICY_FIELDS == (
        "monthly_grant",
        "rollover",
        "at_zero",
        "runaway_multiple",
        "low_ratio",
    )


def test_no_override_is_defaults() -> None:
    assert effective_policy(PLATFORM, None) == PLATFORM
    assert effective_policy(PLATFORM, CreditPolicyOverride()) == PLATFORM
    assert policy_sources(None) == dict.fromkeys(POLICY_FIELDS, "platform")
    assert policy_sources(CreditPolicyOverride()) == dict.fromkeys(POLICY_FIELDS, "platform")


def test_per_field_inheritance() -> None:
    override = CreditPolicyOverride(monthly_grant=D(5000), at_zero=AtZeroMode.PAUSE)
    assert effective_policy(PLATFORM, override) == CreditPolicy(
        D(5000), False, AtZeroMode.PAUSE, D(10), D("0.25")
    )
    assert policy_sources(override) == {
        "monthly_grant": "workspace",
        "rollover": "platform",
        "at_zero": "workspace",
        "runaway_multiple": "platform",
        "low_ratio": "platform",
    }
    # False and 0 are values, not "inherit".
    zeroes = CreditPolicyOverride(monthly_grant=D(0), rollover=False, low_ratio=D(0))
    rolling = CreditPolicy(D(2000), True, AtZeroMode.CONTINUE_AND_ALERT, D(10), D("0.25"))
    got = effective_policy(rolling, zeroes)
    assert (got.monthly_grant, got.rollover, got.low_ratio) == (D(0), False, D(0))
    # The platform default moves under a workspace that overrides only some fields.
    a = CreditPolicyOverride(runaway_multiple=D(3))
    moved = CreditPolicy(D(1500), False, AtZeroMode.CONTINUE_AND_ALERT, D(10), D("0.2"))
    assert effective_policy(moved, a).runaway_multiple == D(3)
    assert effective_policy(moved, None).runaway_multiple == D(10)


def test_setting_round_trip() -> None:
    stored = policy_to_setting(PLATFORM)
    assert stored == {
        "monthly_grant": "2000",
        "rollover": False,
        "at_zero": "continue_and_alert",
        "runaway_multiple": "10",
        "low_ratio": "0.25",
    }
    assert all(not isinstance(v, float) for v in stored.values())
    assert policy_from_setting(stored) == PLATFORM
    assert policy_from_setting(None) == DEFAULT_CREDIT_POLICY


@pytest.mark.parametrize(
    ("field", "bad"),
    [
        ("low_ratio", "abc"),
        ("low_ratio", "1"),
        ("low_ratio", "-0.1"),
        ("low_ratio", 0.5),  # a float is never read as money
        ("low_ratio", "0.12345"),
        ("monthly_grant", "1000001"),
        ("monthly_grant", "-1"),
        ("monthly_grant", "NaN"),
        ("monthly_grant", True),
        ("rollover", "yes"),
        ("at_zero", "stop"),
        ("runaway_multiple", "0.5"),
        ("runaway_multiple", "1001"),
        ("runaway_multiple", "2.555"),
        ("runaway_multiple", None),
    ],
)
def test_bad_setting_falls_back_per_field(field: str, bad: Any) -> None:
    stored: dict[str, Any] = policy_to_setting(PLATFORM)
    stored[field] = bad
    got = policy_from_setting(stored)
    for name in POLICY_FIELDS:
        expected = DEFAULT_CREDIT_POLICY if name == field else PLATFORM
        assert getattr(got, name) == getattr(expected, name), name
    # A missing key falls back the same way.
    del stored[field]
    assert getattr(policy_from_setting(stored), field) == getattr(DEFAULT_CREDIT_POLICY, field)


def test_integer_amounts_are_read() -> None:
    got = policy_from_setting({**policy_to_setting(PLATFORM), "monthly_grant": 3000})
    assert got.monthly_grant == D(3000)


def test_runaway_cap_and_over_cap() -> None:
    policy = DEFAULT_CREDIT_POLICY  # 5 x 1,500
    assert runaway_cap(policy, D(0)) == D(7500)
    # More credited than the grant this cycle (roll-over, top-ups): the cap follows it.
    assert runaway_cap(policy, D(4000)) == D(20000)
    assert not over_cap(D("7499.9999"), policy, D(1500))
    assert over_cap(D(7500), policy, D(1500))
    # No grant: the cycle's credits are the base; nothing at all means no cap.
    no_grant = CreditPolicy(D(0), False, AtZeroMode.CONTINUE_AND_ALERT, D(5), D("0.2"))
    assert runaway_cap(no_grant, D(100)) == D(500)
    assert runaway_cap(no_grant, D(0)) is None
    assert not over_cap(D(10**9), no_grant, D(0))
    fractional = CreditPolicy(D(1000), False, AtZeroMode.PAUSE, D("2.5"), D("0.2"))
    assert runaway_cap(fractional, D(0)) == D(2500)


def test_pauses_at_zero() -> None:
    # Nothing blocks by default (AC12).
    assert DEFAULT_CREDIT_POLICY.pauses_at_zero is False
    assert effective_policy(DEFAULT_CREDIT_POLICY, None).pauses_at_zero is False
    paused = effective_policy(DEFAULT_CREDIT_POLICY, CreditPolicyOverride(at_zero=AtZeroMode.PAUSE))
    assert paused.pauses_at_zero is True


def test_credit_state_takes_the_low_line() -> None:
    assert credit_state(D(300), D(1000)) is CreditState.OK
    assert credit_state(D(300), D(1000), D("0.5")) is CreditState.LOW
    assert credit_state(D(500), D(1000), D("0.5")) is CreditState.LOW
    assert credit_state(D(1), D(1000), D(0)) is CreditState.OK
    assert credit_state(D(0), D(1000), D(0)) is CreditState.EXHAUSTED

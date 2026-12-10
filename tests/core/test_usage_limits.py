"""Usage limits (#717, ADR 0763): pure resolution of the effective cap and the stored default."""

from __future__ import annotations

from decimal import Decimal

from app.core.ai_usage import AllowanceBehaviour
from app.core.usage_limits import (
    LIMIT_KEYS,
    LimitMode,
    UsageLimit,
    defaults_from_setting,
    defaults_to_setting,
    effective_limit,
    limit_error,
    resolve_allowance,
)

PAUSE = UsageLimit(Decimal(300), LimitMode.PAUSE)
ALERT = UsageLimit(Decimal(50))


def test_nothing_set_is_unlimited_and_unlocked() -> None:
    e = resolve_allowance(None, None, None, None)
    assert (e.included, e.locked, e.source) == (None, False, "none")
    assert effective_limit(None, None).limit.limit is None


def test_override_beats_plan_beats_default() -> None:
    d = resolve_allowance(Decimal(10), AllowanceBehaviour.CONTINUE, PAUSE, ALERT)
    assert (d.included, d.behaviour, d.locked, d.source) == (
        Decimal(300),
        AllowanceBehaviour.PAUSE,
        True,
        "workspace",
    )
    p = resolve_allowance(Decimal(10), AllowanceBehaviour.CONTINUE, None, ALERT)
    assert (p.included, p.behaviour, p.locked, p.source) == (
        Decimal(10),
        AllowanceBehaviour.CONTINUE,
        False,
        "plan",
    )
    g = resolve_allowance(None, None, None, ALERT)
    assert (g.included, g.behaviour, g.locked, g.source) == (
        Decimal(50),
        AllowanceBehaviour.CONTINUE,
        True,
        "platform",
    )


def test_override_with_no_limit_means_unlimited_for_this_workspace() -> None:
    e = resolve_allowance(None, None, UsageLimit(None), PAUSE)
    assert (e.included, e.locked) == (None, False)
    assert effective_limit(UsageLimit(None), PAUSE).source == "workspace"


def test_limit_errors() -> None:
    assert limit_error("voice_minutes", Decimal("60.1")) is None
    assert limit_error("voice_minutes", Decimal("10.05")) == "bad_step"
    assert limit_error("seats", Decimal("2.5")) == "bad_step"
    assert limit_error("ai_drafts", Decimal(-1)) == "out_of_range"
    assert limit_error("ai_drafts", Decimal(2_000_000)) == "out_of_range"
    assert limit_error("nope", Decimal(1)) == "unknown_limit"


def test_stored_default_round_trips_and_ignores_junk() -> None:
    stored = defaults_to_setting(
        {"seats": UsageLimit(Decimal(10), LimitMode.PAUSE), "ai_drafts": UsageLimit(None)}
    )
    assert stored == {"limits": {"seats": {"limit": "10", "mode": "pause"}}}
    assert defaults_from_setting(stored) == {"seats": UsageLimit(Decimal(10), LimitMode.PAUSE)}
    junk = {
        "limits": {
            "seats": {"limit": "x"},
            "bogus": {"limit": "1"},
            "ai_drafts": {"limit": "1", "mode": "?"},
        }
    }
    assert defaults_from_setting(junk) == {
        "ai_drafts": UsageLimit(Decimal(1), LimitMode.ALERT_ONLY)
    }
    assert defaults_from_setting(None) == {}
    assert len(LIMIT_KEYS) == 10

"""AI feature modes (ADR 0212, ADR 0210 §6): `off` < `shadow` < `on`; the effective mode is the
strictest of the deployment default and the workspace's switches; `enabled` means `on`."""

from __future__ import annotations

import itertools

import pytest

from app.core import copy
from app.core.ai_features import (
    MASTER_KEY,
    SHADOW_FEATURES,
    AIFeature,
    AIMode,
    DeploymentSwitches,
    FeatureReason,
    decide,
    disabled_error,
    master_decision,
    master_mode,
    stricter,
)
from app.core.config import Settings
from app.core.shadow import JOB_FEATURE

MODES = list(AIMode)


def deployment(default: AIMode = AIMode.ON, *, ai: bool = True) -> DeploymentSwitches:
    return DeploymentSwitches(ai_enabled=ai, features={}, default_mode=default)


@pytest.mark.parametrize(("a", "b"), list(itertools.product(MODES, repeat=2)))
def test_stricter_is_the_minimum(a: AIMode, b: AIMode) -> None:
    order = [AIMode.OFF, AIMode.SHADOW, AIMode.ON]
    assert stricter(a, b) is order[min(order.index(a), order.index(b))]
    assert stricter(a, b) is stricter(b, a)


def test_stricter_needs_a_mode() -> None:
    with pytest.raises(ValueError, match="at least one"):
        stricter()


@pytest.mark.parametrize("feature", sorted(SHADOW_FEATURES))
@pytest.mark.parametrize(("dep", "ws_all", "ws_feature"), list(itertools.product(MODES, repeat=3)))
def test_effective_mode_is_the_strictest(
    feature: AIFeature, dep: AIMode, ws_all: AIMode, ws_feature: AIMode
) -> None:
    workspace = {MASTER_KEY: ws_all is not AIMode.OFF, feature.value: ws_feature is not AIMode.OFF}
    modes = {MASTER_KEY: ws_all, feature.value: ws_feature}
    d = decide(feature, deployment(dep), workspace, modes=modes)
    assert d.mode is stricter(dep, ws_all, ws_feature)
    assert d.enabled is (d.mode is AIMode.ON)
    assert d.shadow is (d.mode is AIMode.SHADOW)
    assert d.deployment_mode is dep
    assert d.workspace_mode is stricter(ws_all, ws_feature)


def test_reasons_name_the_switch_that_decided() -> None:
    f = AIFeature.DOCUMENT_READING
    assert decide(f, deployment(AIMode.SHADOW), {}).reason is FeatureReason.SHADOW_FOR_DEPLOYMENT
    shadow_ws = decide(f, deployment(), {f.value: True}, modes={f.value: AIMode.SHADOW})
    assert shadow_ws.reason is FeatureReason.SHADOW_FOR_WORKSPACE
    assert decide(f, deployment(AIMode.OFF), {}).reason is FeatureReason.AI_OFF_FOR_DEPLOYMENT
    # Off wins over shadow, whichever side says it.
    off_ws = decide(f, deployment(AIMode.SHADOW), {f.value: False}, modes={f.value: AIMode.OFF})
    assert off_ws.mode is AIMode.OFF
    assert off_ws.reason is FeatureReason.FEATURE_OFF_FOR_WORKSPACE
    master_shadow = decide(f, deployment(), {MASTER_KEY: True}, modes={MASTER_KEY: AIMode.SHADOW})
    assert master_shadow.mode is AIMode.SHADOW


def test_rows_without_a_mode_mean_on_when_enabled() -> None:
    f = AIFeature.FOLLOW_UPS
    assert decide(f, deployment(), {f.value: True}).mode is AIMode.ON
    assert decide(f, deployment(), {f.value: False}).mode is AIMode.OFF


@pytest.mark.parametrize("feature", sorted(set(AIFeature) - SHADOW_FEATURES))
def test_shadow_means_off_for_a_feature_that_cannot_run_unseen(feature: AIFeature) -> None:
    d = decide(feature, deployment(AIMode.SHADOW), {})
    assert d.mode is AIMode.OFF
    assert not d.enabled
    assert d.reason is FeatureReason.SHADOW_UNSUPPORTED


def test_every_shadow_job_belongs_to_a_feature_that_supports_shadow() -> None:
    assert set(JOB_FEATURE.values()) == SHADOW_FEATURES


def test_master_mode_and_reason() -> None:
    assert master_mode(deployment(), {}) is AIMode.ON
    assert master_mode(deployment(AIMode.SHADOW), {}) is AIMode.SHADOW
    assert master_mode(deployment(ai=False), {}) is AIMode.OFF
    assert master_mode(deployment(), {MASTER_KEY: True}, {MASTER_KEY: AIMode.SHADOW}) is (
        AIMode.SHADOW
    )
    assert master_decision(deployment(AIMode.SHADOW), {}) is FeatureReason.SHADOW_FOR_DEPLOYMENT
    assert (
        master_decision(deployment(), {MASTER_KEY: True}, {MASTER_KEY: AIMode.SHADOW})
        is FeatureReason.SHADOW_FOR_WORKSPACE
    )
    assert master_decision(deployment(AIMode.OFF), {}) is FeatureReason.AI_OFF_FOR_DEPLOYMENT


def test_disabled_error_in_shadow_says_it_is_measuring() -> None:
    d = decide(AIFeature.COLLECTIONS, deployment(AIMode.SHADOW), {})
    err = disabled_error(d)
    assert err.details is not None
    assert err.details["code"] == "ai_feature_disabled"
    assert err.details["reason"] == "shadow_for_deployment"
    assert "background" in err.message
    assert "agent" not in err.message.lower()


def test_every_reason_and_mode_has_copy() -> None:
    assert set(copy.AI_FEATURE_REASONS) == {r.value for r in FeatureReason}
    assert set(copy.AI_MODE_LABELS) == {m.value for m in AIMode}
    for text in (*copy.AI_FEATURE_REASONS.values(), *copy.AI_MODE_LABELS.values()):
        assert "agent" not in text.lower()


def test_ai_default_mode_setting_reaches_the_deployment_switches() -> None:
    settings = Settings(_env_file=None, ai_default_mode="shadow")  # type: ignore[call-arg]
    assert settings.ai_switches.default_mode is AIMode.SHADOW
    assert Settings(_env_file=None).ai_switches.default_mode is AIMode.ON  # type: ignore[call-arg]
    with pytest.raises(ValueError, match="ai_default_mode"):
        Settings(_env_file=None, ai_default_mode="maybe")  # type: ignore[call-arg]


def test_a_paused_allowance_stops_on_but_not_shadow() -> None:
    """ADR 0214 x ADR 0212: pause applies to billable (`on`) work only."""
    f = AIFeature.DOCUMENT_READING
    paused = {f.value}
    on = decide(f, deployment(), {}, paused=paused)
    assert (on.mode, on.reason, on.enabled) == (
        AIMode.OFF,
        FeatureReason.ALLOWANCE_EXHAUSTED,
        False,
    )
    shadow = decide(f, deployment(), {f.value: True}, modes={f.value: AIMode.SHADOW}, paused=paused)
    assert (shadow.mode, shadow.reason) == (AIMode.SHADOW, FeatureReason.SHADOW_FOR_WORKSPACE)
    # Switches that are off still come first.
    off = decide(f, deployment(), {f.value: False}, paused=paused)
    assert off.reason is FeatureReason.FEATURE_OFF_FOR_WORKSPACE
    assert disabled_error(on).details["reason"] == "allowance_exhausted"  # type: ignore[index]

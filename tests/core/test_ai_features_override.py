"""The platform AI override in `decide()` (#716, ADR 0706): reason `platform_override` comes
right after the deployment's switches, ahead of the workspace's own, shadow, credits and the
allowance; it stops shadow too; `master_decision` reports it for all AI; the 409 copy; the
request service reads it once."""

from __future__ import annotations

from typing import Literal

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
    platform_turns_off,
)
from app.core.exceptions import ConflictError
from app.core.tenancy import TenantContext
from app.services.ai_feature_service import AIFeatureService
from tests.ai_switches import deployment
from tests.services.test_ai_feature_service import FakeRepo, Recorder

P = AIFeature.PURSER
OVERRIDE = FeatureReason.PLATFORM_OVERRIDE
ALL: Literal["all"] = "all"


# ---------------------------------------------------------------- AC1 decision order


@pytest.mark.parametrize("platform_off", [ALL, frozenset({P.value})])
def test_override_beats_workspace_and_shadow(
    platform_off: frozenset[str] | Literal["all"],
) -> None:
    off = platform_off  # "all" or the feature
    # Plain: on without the override, off with it.
    assert decide(P, deployment(), {}).reason is FeatureReason.ON
    d = decide(P, deployment(), {}, platform_off=off)
    assert (d.enabled, d.mode, d.reason) == (False, AIMode.OFF, OVERRIDE)
    assert d.workspace_enabled is True  # the workspace's own switch is untouched
    # Ahead of the workspace's master and feature switches.
    for ws in ({MASTER_KEY: False}, {P.value: False}):
        assert decide(P, deployment(), ws, platform_off=off).reason is OVERRIDE
    # Ahead of shadow (workspace and deployment), and shadow does not run: off means off.
    shadow_feature = AIFeature.SMART_INBOX
    assert shadow_feature in SHADOW_FEATURES
    feature_off: frozenset[str] | Literal["all"] = (
        ALL if off == ALL else frozenset({shadow_feature.value})
    )
    ws_shadow = decide(
        shadow_feature,
        deployment(),
        {},
        modes={shadow_feature.value: AIMode.SHADOW},
        platform_off=feature_off,
    )
    assert (ws_shadow.mode, ws_shadow.reason, ws_shadow.shadow) == (AIMode.OFF, OVERRIDE, False)
    dep_shadow = DeploymentSwitches(
        ai_enabled=True, features={f: True for f in AIFeature}, default_mode=AIMode.SHADOW
    )
    d = decide(shadow_feature, dep_shadow, {}, platform_off=feature_off)
    assert (d.mode, d.reason) == (AIMode.OFF, OVERRIDE)
    # A feature that can't run in shadow keeps the override reason, not `shadow_unsupported`.
    d = decide(P, dep_shadow, {}, platform_off=off)
    assert (d.mode, d.reason) == (AIMode.OFF, OVERRIDE)
    # Ahead of credits and the allowance.
    d = decide(
        P,
        deployment(),
        {},
        paused=frozenset({P.value}),
        credits_exhausted=True,
        credits_cap_reached=True,
        platform_off=off,
    )
    assert d.reason is OVERRIDE


def test_override_of_chosen_features_leaves_the_others() -> None:
    off = frozenset({P.value, AIFeature.VOICE_NOTES.value})
    assert decide(AIFeature.VOICE_NOTES, deployment(), {}, platform_off=off).reason is OVERRIDE
    assert decide(AIFeature.DOCUMENT_DRAFTING, deployment(), {}, platform_off=off).enabled
    # Onboarding import is a feature like any other and may be overridden.
    onboarding = frozenset({AIFeature.ONBOARDING_IMPORT.value})
    assert (
        decide(AIFeature.ONBOARDING_IMPORT, deployment(), {}, platform_off=onboarding).reason
        is OVERRIDE
    )
    # "all" is a string: never matched as a collection of letters.
    assert platform_turns_off(P, ALL)
    assert not platform_turns_off(P, frozenset())
    assert platform_turns_off(P, frozenset({"all"})) is False  # a set holding "all" is a key


def test_deployment_off_wins() -> None:
    offs: tuple[frozenset[str] | Literal["all"], ...] = (ALL, frozenset({P.value}))
    for off in offs:
        d = decide(P, deployment(ai=False), {}, platform_off=off)
        assert d.reason is FeatureReason.AI_OFF_FOR_DEPLOYMENT
        d = decide(P, deployment([P]), {}, platform_off=off)
        assert d.reason is FeatureReason.FEATURE_OFF_FOR_DEPLOYMENT
    off_mode = DeploymentSwitches(
        ai_enabled=True, features={f: True for f in AIFeature}, default_mode=AIMode.OFF
    )
    assert decide(P, off_mode, {}, platform_off=ALL).reason is FeatureReason.AI_OFF_FOR_DEPLOYMENT


def test_master_decision_all_off() -> None:
    assert master_decision(deployment(), {}, platform_off=ALL) is OVERRIDE
    # Ahead of the workspace's own master switch and shadow.
    assert master_decision(deployment(), {MASTER_KEY: False}, platform_off=ALL) is OVERRIDE
    shadow = {MASTER_KEY: AIMode.SHADOW}
    assert master_decision(deployment(), {}, shadow, platform_off=ALL) is OVERRIDE
    # The deployment still wins.
    assert (
        master_decision(deployment(ai=False), {}, platform_off=ALL)
        is FeatureReason.AI_OFF_FOR_DEPLOYMENT
    )
    # Chosen features only: the workspace-wide switch stays on.
    assert master_decision(deployment(), {}, platform_off=frozenset({P.value})) is (
        FeatureReason.ON
    )
    assert master_decision(deployment(), {}) is FeatureReason.ON


def test_disabled_error_names_the_override() -> None:
    err = disabled_error(decide(P, deployment(), {}, platform_off=ALL))
    assert isinstance(err, ConflictError)  # 409
    assert err.details == {
        "code": "ai_feature_disabled",
        "feature": "purser",
        "reason": "platform_override",
    }
    assert err.message == (
        f"{copy.AI_FEATURE_NAMES['purser']} is turned off for this workspace by EximFlow. "
        f"{copy.AI_FEATURE_MANUAL['purser']} Contact us to turn it back on."
    )
    assert copy.AI_FEATURE_REASONS["platform_override"] == "Off: turned off by EximFlow"
    for text in (err.message, copy.AI_FEATURE_REASONS["platform_override"]):
        assert "agent" not in text.lower()


# ---------------------------------------------------------------- the request service


class OverrideRepo(FakeRepo):
    def __init__(self, off: frozenset[str] | Literal["all"]) -> None:
        super().__init__()
        self.off = off
        self.override_reads = 0

    async def platform_off(self) -> frozenset[str] | Literal["all"]:  # type: ignore[override]
        self.override_reads += 1
        return self.off


async def test_service_reads_the_override_once_and_shows_it(tenant_a: TenantContext) -> None:
    repo = OverrideRepo(frozenset({P.value}))
    svc = AIFeatureService(tenant_a, repo, Recorder(), Recorder(), deployment=deployment())  # type: ignore[arg-type]
    assert not await svc.enabled(P)
    assert await svc.enabled(AIFeature.DOCUMENT_DRAFTING)
    view = await svc.overview()
    assert repo.override_reads == 1  # cached for the service instance (the request)
    purser = next(f for f in view.features if f.key is P)
    assert (purser.enabled, purser.reason, purser.reason_label) == (
        False,
        OVERRIDE,
        "Off: turned off by EximFlow",
    )
    assert view.enabled is True
    assert view.reason is FeatureReason.ON

    everything = OverrideRepo(ALL)
    svc = AIFeatureService(tenant_a, everything, Recorder(), Recorder(), deployment=deployment())  # type: ignore[arg-type]
    view = await svc.overview()
    assert (view.enabled, view.reason, view.mode) == (False, OVERRIDE, AIMode.OFF)
    assert all(f.reason is OVERRIDE and not f.enabled for f in view.features)
    # Deployment off: no override read at all.
    quiet = OverrideRepo(ALL)
    svc = AIFeatureService(tenant_a, quiet, Recorder(), Recorder(), deployment=deployment([P]))  # type: ignore[arg-type]
    assert (await svc.decision(P)).reason is FeatureReason.FEATURE_OFF_FOR_DEPLOYMENT
    assert quiet.override_reads == 0

"""AG2 wave base (#64, ADR 0456): the six new AI switches, their deployment flags and the four
desk automation keys with their allowed actions."""

from __future__ import annotations

import pytest

from app.core import copy
from app.core.ai_features import (
    SHADOW_FEATURES,
    AIFeature,
    AIMode,
    FeatureReason,
    decide,
)
from app.core.approval_constants import (
    AUTOMATION_ACTIONS,
    NEVER_AUTOMATIC,
    ActionType,
    AutomationKey,
)
from app.core.config import Settings
from app.core.desk_constants import DeskKey

NEW = (
    AIFeature.DOCUMENTATION_DESK,
    AIFeature.LOGISTICS_DESK,
    AIFeature.COLLECTIONS_DESK,
    AIFeature.SALES_DESK,
    AIFeature.FORM_DRAFTS,
    AIFeature.REPORT_QUESTIONS,
)
DESKS = NEW[:4]
HELPERS = NEW[4:]


def _settings() -> Settings:
    return Settings(_env_file=None)  # type: ignore[call-arg]


@pytest.mark.parametrize("feature", NEW)
def test_ac3_deployment_flags(monkeypatch: pytest.MonkeyPatch, feature: AIFeature) -> None:
    defaults = _settings().ai_switches
    assert all(defaults.features[f] for f in NEW)
    before = {f: decide(f, defaults, {}) for f in AIFeature}
    assert all(before[f].enabled for f in NEW)

    monkeypatch.setenv(f"AI_{feature.value.upper()}_ENABLED", "false")
    switches = _settings().ai_switches
    d = decide(feature, switches, {})
    assert not d.enabled
    assert d.reason is FeatureReason.FEATURE_OFF_FOR_DEPLOYMENT
    for other in AIFeature:
        if other is not feature:
            assert decide(other, switches, {}) == before[other], other


def test_ac4_desk_keys_and_actions() -> None:
    a = ActionType
    assert {k: AUTOMATION_ACTIONS[k] for k in AUTOMATION_ACTIONS if k.value.endswith("_desk")} == {
        AutomationKey.DOCUMENTATION_DESK: {
            a.REQUEST_AMENDMENT,
            a.SEND_DOCUMENT,
            a.SEND_MESSAGE,
            a.SEND_REMINDER,
            a.FINALIZE_DOCUMENT,
            a.APPLY_RECORD_CHANGE,
            a.GOVERNMENT_FILING,
        },
        AutomationKey.LOGISTICS_DESK: {
            a.SEND_REMINDER,
            a.SEND_MESSAGE,
            a.SUBMIT_SHIPPING_INSTRUCTIONS,
            a.SEND_BUYER_UPDATE,
            a.SELECT_FREIGHT_QUOTE,
            a.APPLY_RECORD_CHANGE,
        },
        AutomationKey.COLLECTIONS_DESK: {
            a.SEND_PAYMENT_REMINDER,
            a.REQUEST_AMENDMENT,
            a.SEND_MESSAGE,
        },
        AutomationKey.SALES_DESK: {a.SEND_MESSAGE, a.SEND_REMINDER, a.SEND_DOCUMENT},
    }
    assert set(AUTOMATION_ACTIONS) == set(AutomationKey)
    assert AUTOMATION_ACTIONS[AutomationKey.PURSER] == frozenset(ActionType)
    # A government filing from the Documentation desk is always a proposal a person approves.
    assert a.GOVERNMENT_FILING in NEVER_AUTOMATIC
    for d in DeskKey:
        assert AIFeature(f"{d}_desk") in SHADOW_FEATURES
        assert AutomationKey(f"{d}_desk").value == AIFeature(f"{d}_desk").value
        assert copy.AUTOMATION_NAMES[f"{d}_desk"] == copy.AI_FEATURE_NAMES[f"{d}_desk"]
    for helper in HELPERS:
        assert helper not in SHADOW_FEATURES
    for f in NEW:
        for group in (copy.AI_FEATURE_NAMES, copy.AI_FEATURE_DESCRIPTIONS, copy.AI_FEATURE_MANUAL):
            assert group[f.value]
            assert "agent" not in group[f.value].lower()


def test_ac7_ai_off_turns_the_new_switches_off(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("AI_ENABLED", "false")
    switches = _settings().ai_switches
    for f in NEW:
        d = decide(f, switches, {})
        assert not d.enabled
        assert d.mode is AIMode.OFF
        assert d.reason is FeatureReason.AI_OFF_FOR_DEPLOYMENT


def test_ac7_deployment_shadow_runs_the_desks_and_turns_the_helpers_off(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("AI_DEFAULT_MODE", "shadow")
    switches = _settings().ai_switches
    for f in DESKS:
        d = decide(f, switches, {})
        assert d.mode is AIMode.SHADOW
        assert d.reason is FeatureReason.SHADOW_FOR_DEPLOYMENT
    for f in HELPERS:
        d = decide(f, switches, {})
        assert d.mode is AIMode.OFF
        assert d.reason is FeatureReason.SHADOW_UNSUPPORTED

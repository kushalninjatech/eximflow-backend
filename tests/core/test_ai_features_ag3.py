"""AG3 wave base (#108, ADR 0463): the `voice_notes` and `translation` switches, their deployment
flags, the two approval risk flags with their labels, and the owner-channel value sets."""

from __future__ import annotations

from datetime import timedelta

import pytest

from app.core import copy
from app.core import owner_channel_constants as oc
from app.core.ai_features import SHADOW_FEATURES, AIFeature, AIMode, FeatureReason, decide
from app.core.approval_constants import RiskFlag
from app.core.config import Settings

NEW = (AIFeature.VOICE_NOTES, AIFeature.TRANSLATION)


def _settings() -> Settings:
    return Settings(_env_file=None)  # type: ignore[call-arg]


@pytest.mark.parametrize("feature", NEW)
def test_ac2_deployment_flags(monkeypatch: pytest.MonkeyPatch, feature: AIFeature) -> None:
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


def test_ac2_ai_off_and_deployment_shadow(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("AI_ENABLED", "false")
    switches = _settings().ai_switches
    for f in NEW:
        d = decide(f, switches, {})
        assert not d.enabled
        assert d.mode is AIMode.OFF
        assert d.reason is FeatureReason.AI_OFF_FOR_DEPLOYMENT

    monkeypatch.delenv("AI_ENABLED")
    monkeypatch.setenv("AI_DEFAULT_MODE", "shadow")
    switches = _settings().ai_switches
    # #127 added the voice notes shadow run (`voice_note_reading`); translation's comes with #131.
    assert AIFeature.VOICE_NOTES in SHADOW_FEATURES
    voice = decide(AIFeature.VOICE_NOTES, switches, {})
    assert not voice.enabled
    assert voice.mode is AIMode.SHADOW
    for f in NEW:
        if f is AIFeature.VOICE_NOTES:
            continue
        assert f not in SHADOW_FEATURES
        d = decide(f, switches, {})
        assert not d.enabled
        assert d.mode is AIMode.OFF
        assert d.reason is FeatureReason.SHADOW_UNSUPPORTED


def test_ac3_risk_flags_labels_and_enums() -> None:
    for value in ("voice_origin", "translated"):
        flag = RiskFlag(value)
        label = copy.SCAN_FINDING_LABELS[flag.value]
        assert label
        assert "agent" not in label.lower()
    for f in NEW:
        for group in (copy.AI_FEATURE_NAMES, copy.AI_FEATURE_DESCRIPTIONS, copy.AI_FEATURE_MANUAL):
            assert group[f.value]
            assert "agent" not in group[f.value].lower()

    assert [v.value for v in oc.UserChannelKind] == ["whatsapp"]
    assert [v.value for v in oc.ApprovalTokenAction] == ["approve", "reject", "step_up"]
    assert [v.value for v in oc.VoiceNoteOrigin] == [
        "owner_app",
        "owner_whatsapp",
        "party_whatsapp",
        "upload",
    ]
    assert [v.value for v in oc.VoiceNoteStatus] == [
        "stored",
        "transcribing",
        "transcribed",
        "failed",
    ]
    assert [v.value for v in oc.VoiceProposalKind] == [
        "task",
        "note",
        "memory",
        "reply",
        "question",
    ]
    assert [v.value for v in oc.VoiceProposalStatus] == ["proposed", "accepted", "rejected"]
    assert timedelta(minutes=15) == oc.APPROVAL_TOKEN_TTL
    assert timedelta(hours=24) == oc.PHONE_RELINK_SUSPENSION
    assert oc.E164_PATTERN == r"^\+[1-9][0-9]{6,14}$"

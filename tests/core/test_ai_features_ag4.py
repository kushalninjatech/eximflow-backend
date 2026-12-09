"""AG4 wave base (#138, ADR 0268): the `external_agents` switch (off for the deployment by
default), the two never-automatic actions, the automation key, risk flags, thread channel `a2a`
and their labels."""

from __future__ import annotations

from decimal import Decimal

import pytest
from hypothesis import given
from hypothesis import strategies as st

from app.core import copy
from app.core import external_systems_constants as es
from app.core.ai_features import SHADOW_FEATURES, AIFeature, AIMode, FeatureReason, decide
from app.core.ai_usage import Meter, meters_pausing
from app.core.approval_constants import (
    ACTIONS,
    APPROVAL_CHANNELS,
    AUTOMATION_ACTIONS,
    NEVER_AUTOMATIC,
    ActionType,
    ApprovalRoute,
    AutomationKey,
    AutonomyLevel,
    RecipientClass,
    RiskFlag,
    RouteReason,
)
from app.core.autonomy import ActionView, PolicyView, RecipientView, decide_route
from app.core.config import Settings
from app.core.constants import Channel
from app.core.integration_constants import ThreadChannel
from app.core.provenance import ContentProvenance, Provenance

FEATURE = AIFeature.EXTERNAL_AGENTS
NEW_ACTIONS = (ActionType.SUBMIT_BOOKING_REQUEST, ActionType.VERIFY_AGENT_ENDPOINT)


def _settings() -> Settings:
    return Settings(_env_file=None)  # type: ignore[call-arg]


def test_ac4_deployment_flag_default_off(monkeypatch: pytest.MonkeyPatch) -> None:
    assert _settings().ai_external_agents_enabled is False
    switches = _settings().ai_switches
    assert switches.features[FEATURE] is False
    d = decide(FEATURE, switches, {})
    assert not d.enabled
    assert d.mode is AIMode.OFF
    assert d.reason is FeatureReason.FEATURE_OFF_FOR_DEPLOYMENT
    # A workspace can't turn it on beyond the deployment.
    d = decide(FEATURE, switches, {"external_agents": True, "all": True})
    assert not d.enabled
    assert d.reason is FeatureReason.FEATURE_OFF_FOR_DEPLOYMENT

    before = {f: decide(f, switches, {}) for f in AIFeature}
    monkeypatch.setenv("AI_EXTERNAL_AGENTS_ENABLED", "true")
    on = _settings().ai_switches
    d = decide(FEATURE, on, {})
    assert d.enabled
    assert d.reason is FeatureReason.ON
    for other in AIFeature:
        if other is not FEATURE:
            assert decide(other, on, {}) == before[other], other

    # No shadow runs: shadow for the deployment means off.
    assert FEATURE not in SHADOW_FEATURES
    monkeypatch.setenv("AI_DEFAULT_MODE", "shadow")
    d = decide(FEATURE, _settings().ai_switches, {})
    assert not d.enabled
    assert d.reason is FeatureReason.SHADOW_UNSUPPORTED


def test_ac5_ai_off(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("AI_EXTERNAL_AGENTS_ENABLED", "true")
    monkeypatch.setenv("AI_ENABLED", "false")
    switches = _settings().ai_switches
    d = decide(FEATURE, switches, {})
    assert not d.enabled
    assert d.mode is AIMode.OFF
    assert d.reason is FeatureReason.AI_OFF_FOR_DEPLOYMENT
    for f in AIFeature:
        other = decide(f, switches, {})
        assert not other.enabled
        assert other.reason is FeatureReason.AI_OFF_FOR_DEPLOYMENT

    # The new flag changes no other feature's decision, with AI on or off.
    for ai in ("true", "false"):
        monkeypatch.setenv("AI_ENABLED", ai)
        monkeypatch.setenv("AI_EXTERNAL_AGENTS_ENABLED", "false")
        off = _settings().ai_switches
        monkeypatch.setenv("AI_EXTERNAL_AGENTS_ENABLED", "true")
        on = _settings().ai_switches
        for f in AIFeature:
            if f is not FEATURE:
                assert decide(f, off, {}) == decide(f, on, {}), (ai, f)


def test_ac4_keys_actions_labels() -> None:
    assert AutomationKey("external_agents") is AutomationKey.EXTERNAL_AGENTS
    assert AUTOMATION_ACTIONS[AutomationKey.EXTERNAL_AGENTS] == frozenset(
        {ActionType.SEND_MESSAGE, ActionType.SEND_BUYER_UPDATE, ActionType.SEND_DOCUMENT}
    )
    assert ActionType.SUBMIT_BOOKING_REQUEST in AUTOMATION_ACTIONS[AutomationKey.LOGISTICS_DESK]
    # Purser may propose anything, the new actions included.
    assert set(NEW_ACTIONS) <= AUTOMATION_ACTIONS[AutomationKey.PURSER]

    booking = ACTIONS[ActionType.SUBMIT_BOOKING_REQUEST]
    assert (booking.sends_message, booking.affects_money, booking.is_decision) == (
        False,
        True,
        True,
    )
    assert not booking.applies_internally
    assert booking.outbox_kind == "approval.submit_booking_request"
    verify = ACTIONS[ActionType.VERIFY_AGENT_ENDPOINT]
    assert (verify.sends_message, verify.affects_money, verify.is_decision) == (False, False, True)
    assert verify.applies_internally
    for t in NEW_ACTIONS:
        assert ACTIONS[t].never_automatic
        assert not ACTIONS[t].tainted_trigger_allowed

    assert ThreadChannel("a2a") is ThreadChannel.A2A
    assert "a2a" not in {c.value for c in Channel}
    assert APPROVAL_CHANNELS == ("email", "whatsapp", "phone", "portal", "a2a")
    assert RiskFlag("external_client_draft") is RiskFlag.EXTERNAL_CLIENT_DRAFT
    assert RiskFlag("agent_channel") is RiskFlag.AGENT_CHANNEL
    assert meters_pausing("external_agents") == (Meter.EXTERNAL_AGENT_CALLS,)

    labels = [
        copy.AUTOMATION_NAMES["external_agents"],
        copy.AI_FEATURE_NAMES["external_agents"],
        copy.AI_FEATURE_DESCRIPTIONS["external_agents"],
        copy.AI_FEATURE_MANUAL["external_agents"],
        copy.ACTION_LABELS["submit_booking_request"],
        copy.ACTION_LABELS["verify_agent_endpoint"],
        copy.SCAN_FINDING_LABELS["external_client_draft"],
        copy.SCAN_FINDING_LABELS["agent_channel"],
    ]
    for label in labels:
        assert label
        assert "agent" not in label.lower()
    assert copy.AUTOMATION_NAMES["external_agents"] == "Connected AI systems"
    assert copy.ACTION_LABELS["submit_booking_request"] == "Send a booking request to the carrier"
    assert copy.ACTION_LABELS["verify_agent_endpoint"] == "Confirm a party's AI system address"


def test_ac4_value_sets() -> None:
    assert [v.value for v in es.McpScope] == ["mcp:read", "mcp:draft", "mcp:read_external_content"]
    assert [v.value for v in es.PartnerConnectionKind] == ["mcp"]
    assert [v.value for v in es.PartnerConnectionStatus] == [
        "pending",
        "active",
        "paused",
        "error",
        "disconnected",
    ]
    assert [v.value for v in es.PartnerToolState] == [
        "approved",
        "changed",
        "not_allowed",
        "write_never",
    ]
    assert [v.value for v in es.AgentEndpointStatus] == [
        "pending",
        "verified",
        "rejected",
        "suspended",
    ]
    assert [v.value for v in es.A2ASkill] == [
        "request_quotation",
        "shipment_status",
        "document_request",
    ]
    assert [v.value for v in es.A2ADirection] == ["inbound", "outbound"]
    assert [v.value for v in es.A2ATaskState] == [
        "submitted",
        "working",
        "input_required",
        "auth_required",
        "completed",
        "canceled",
        "failed",
        "rejected",
    ]
    assert [v.value for v in es.ConnectorType] == ["mcp_grant", "partner", "a2a"]
    assert [v.value for v in es.ExternalCallStatus] == [
        "ok",
        "denied",
        "error",
        "rate_limited",
        "blocked",
    ]


@given(
    t=st.sampled_from(NEW_ACTIONS),
    automation=st.sampled_from(sorted(AutomationKey)),
    level=st.sampled_from(sorted(AutonomyLevel)),
    cls=st.sampled_from(sorted(RecipientClass)),
    first_contact=st.booleans(),
    confidence=st.none() | st.decimals(min_value=0, max_value=1, places=4),
    trigger=st.none() | st.sampled_from(sorted(Provenance)),
    content=st.none() | st.sampled_from(sorted(ContentProvenance)),
    flags=st.lists(st.sampled_from(sorted(RiskFlag)), max_size=2),
    with_policy=st.booleans(),
)
def test_ac2_property_never_automatic(
    t: ActionType,
    automation: AutomationKey,
    level: AutonomyLevel,
    cls: RecipientClass,
    first_contact: bool,
    confidence: Decimal | None,
    trigger: Provenance | None,
    content: ContentProvenance | None,
    flags: list[RiskFlag],
    with_policy: bool,
) -> None:
    assert t in NEVER_AUTOMATIC
    view = ActionView(automation, t, "a2a", None, Decimal("1"), "USD", trigger, content)
    # The most permissive policy there is: the exact action, automation and recipient class.
    p = PolicyView(automation, t, cls, level, Decimal("0"), {}) if with_policy else None
    d = decide_route(
        view, p, confidence, [f.value for f in flags], RecipientView(cls, first_contact)
    )
    assert not d.automatic
    assert d.route is ApprovalRoute.REQUIRE_APPROVAL
    assert d.reason is RouteReason.NEVER_AUTOMATIC

"""AI feature switches (ADR 0080): which AI features run, and why one doesn't.

Pure. A feature runs only when every switch on its path is on:

    AI_ENABLED (deployment) AND AI_<FEATURE>_ENABLED (deployment)
    AND the workspace's "AI" switch AND the workspace's switch for the feature

A workspace can turn a feature off, never on beyond what the deployment allows. A feature that is
off never calls a model and never proposes anything on its own; the manual path for the same work
keeps working (CLAUDE.md hard rule 12: every AI action has a manual twin).
"""

from __future__ import annotations

from collections.abc import Collection, Mapping
from dataclasses import dataclass
from enum import StrEnum
from typing import Final

from app.core import copy
from app.core.exceptions import AIFeatureDisabledError


class AIFeature(StrEnum):
    """One switch per AI feature. Keys match `AutomationKey` where the feature is an automation."""

    # Classify, link and analyse inbound email/WhatsApp; RFQ analysis; reply drafts.
    SMART_INBOX = "smart_inbox"
    # Read uploaded documents into fields (type, fields, second opinion).
    DOCUMENT_READING = "document_reading"
    # The AI review step of the Document check (name/address equivalence, correction drafts).
    DOCUMENT_CHECK = "document_check"
    # "Draft with AI" in document drafting (template variant, LC 45A wording).
    DOCUMENT_DRAFTING = "document_drafting"
    # Automatic chasers for documents and promises (follow-up steps on timers).
    FOLLOW_UPS = "follow_ups"
    # Reading a forwarder's reply into a freight quote.
    FREIGHT_QUOTES = "freight_quotes"
    # Applying carrier tracking to shipments: milestones, ETA, alerts, buyer updates, recovery plans.
    LIVE_TRACKING = "live_tracking"
    # Automatic payment reminders, broker amendment requests, payment advice reading.
    COLLECTIONS = "collections"
    # Purser, the chat assistant.
    PURSER = "purser"
    # Learning from feedback and using what was learned in AI prompts.
    MEMORY = "memory"
    # Skills: procedures Purser follows, and their evaluation.
    SKILLS = "skills"
    # AI column mapping for spreadsheet imports.
    IMPORT_MAPPING = "import_mapping"


# The workspace-wide switch (`PUT /ai/features/all`).
MASTER_KEY: Final = "all"

# Every key a workspace setting may carry (mirrored by a CHECK constraint, migration 0043).
SETTING_KEYS: Final = (MASTER_KEY, *(f.value for f in AIFeature))


class FeatureReason(StrEnum):
    """Why a feature is in its effective state; the first switch that is off wins."""

    ON = "on"
    AI_OFF_FOR_DEPLOYMENT = "ai_off_for_deployment"
    FEATURE_OFF_FOR_DEPLOYMENT = "feature_off_for_deployment"
    AI_OFF_FOR_WORKSPACE = "ai_off_for_workspace"
    FEATURE_OFF_FOR_WORKSPACE = "feature_off_for_workspace"
    # The workspace's switches are on, but a meter this feature uses has reached a `pause`
    # allowance this month (ADR 0214). Clears by itself next month or when the allowance changes.
    ALLOWANCE_EXHAUSTED = "allowance_exhausted"


@dataclass(frozen=True, slots=True)
class DeploymentSwitches:
    """The environment's switches (`Settings.ai_enabled` and one per feature)."""

    ai_enabled: bool
    features: Mapping[AIFeature, bool]

    def allows(self, feature: AIFeature) -> bool:
        return self.ai_enabled and self.features.get(feature, True)


@dataclass(frozen=True, slots=True)
class FeatureDecision:
    feature: AIFeature
    enabled: bool
    reason: FeatureReason
    # What the deployment allows; a workspace can only turn the feature on within this.
    deployment_enabled: bool
    # The workspace's own switch for the feature (True when never set).
    workspace_enabled: bool


def decide(
    feature: AIFeature,
    deployment: DeploymentSwitches,
    workspace: Mapping[str, bool],
    paused: Collection[str] = frozenset(),
) -> FeatureDecision:
    """The effective state of one feature. `workspace` maps setting keys to the stored switch;
    a missing key means on (inherit the deployment). `paused` holds the feature keys a used-up
    `pause` allowance stops this month (ADR 0214); the switches' reasons come first."""
    workspace_ai = workspace.get(MASTER_KEY, True)
    workspace_feature = workspace.get(feature.value, True)
    if not deployment.ai_enabled:
        reason = FeatureReason.AI_OFF_FOR_DEPLOYMENT
    elif not deployment.features.get(feature, True):
        reason = FeatureReason.FEATURE_OFF_FOR_DEPLOYMENT
    elif not workspace_ai:
        reason = FeatureReason.AI_OFF_FOR_WORKSPACE
    elif not workspace_feature:
        reason = FeatureReason.FEATURE_OFF_FOR_WORKSPACE
    elif feature.value in paused:
        reason = FeatureReason.ALLOWANCE_EXHAUSTED
    else:
        reason = FeatureReason.ON
    return FeatureDecision(
        feature=feature,
        enabled=reason is FeatureReason.ON,
        reason=reason,
        deployment_enabled=deployment.allows(feature),
        workspace_enabled=workspace_feature,
    )


def master_decision(deployment: DeploymentSwitches, workspace: Mapping[str, bool]) -> FeatureReason:
    """The workspace-wide "AI" switch: on, or which side turned it off."""
    if not deployment.ai_enabled:
        return FeatureReason.AI_OFF_FOR_DEPLOYMENT
    if not workspace.get(MASTER_KEY, True):
        return FeatureReason.AI_OFF_FOR_WORKSPACE
    return FeatureReason.ON


def disabled_error(decision: FeatureDecision) -> AIFeatureDisabledError:
    """409 `ai_feature_disabled`: names the feature, why it is off and the manual way."""
    key = decision.feature.value
    template = (
        "allowance_exhausted"
        if decision.reason is FeatureReason.ALLOWANCE_EXHAUSTED
        else "disabled"
    )
    message = copy.AI_FEATURE_ERRORS[template].format(
        name=copy.AI_FEATURE_NAMES[key], manual=copy.AI_FEATURE_MANUAL[key]
    )
    return AIFeatureDisabledError(key, decision.reason.value, message)

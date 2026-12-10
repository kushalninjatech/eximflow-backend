"""#709 credits pause: the at-zero pause, the runaway cap and the support alert (ADR 0760)

Moved from `app/core/copy.py` by #799; unchanged."""

from __future__ import annotations

from typing import Final

from app.core.copy.base import AI_FEATURE_ERRORS, AI_FEATURE_REASONS

AI_FEATURE_ERRORS["credits_exhausted"] = (
    "{name} is paused: this month's AI credits are used up. {manual}"
)
AI_FEATURE_ERRORS["credits_cap_reached"] = (
    "{name} is paused: this month's AI use reached the safety limit for this workspace. {manual}"
)
AI_FEATURE_REASONS["credits_exhausted"] = "Paused: AI credits used up"
AI_FEATURE_REASONS["credits_cap_reached"] = "Paused: AI use reached the monthly safety limit"
AI_CREDIT_ALERTS: Final[dict[str, str]] = {
    "exhausted_subject": "AI credits used up: {workspace}",
    "exhausted_summary": "AI credits used up: {workspace}",
    "exhausted_body": (
        "Workspace: {workspace} ({tenant_id})\n"
        "Credits this cycle: {cycle_credited} (since {cycle_started_at})\n"
        "Used up at: {armed_at}\n"
        "\nIts credit policy keeps AI working at 0 credits, so its members see no change. "
        "Usage from now on is recorded as unfunded until credits are added.\n"
        "\nAdd credits or change its policy in the platform console: /ops/credits\n"
    ),
    "cap_subject": "AI use reached the safety limit: {workspace}",
    "cap_summary": "AI use reached the safety limit: {workspace}",
    "cap_body": (
        "Workspace: {workspace} ({tenant_id})\n"
        "AI credits used this cycle: {used} (since {cycle_started_at})\n"
        "Safety limit: {cap} ({multiple} x the larger of the monthly grant {grant} and the "
        "{cycle_credited} credits this cycle)\n"
        "\nAI features that use credits are paused for this workspace until more credits are "
        "added, its limit is raised or the next cycle starts. Manual work carries on.\n"
        "\nAdd credits or change its policy in the platform console: /ops/credits\n"
    ),
}

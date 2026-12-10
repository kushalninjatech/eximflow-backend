"""#716 platform AI override (ADR 0706)

Moved from `app/core/copy.py` by #799; unchanged."""

from __future__ import annotations

from typing import Final

from app.core.copy.base import AI_FEATURE_ERRORS, AI_FEATURE_REASONS, EVENT_LINES, SUBJECT_LABELS

AI_FEATURE_ERRORS["platform_override"] = (
    "{name} is turned off for this workspace by EximFlow. {manual} Contact us to turn it back on."
)
AI_FEATURE_REASONS["platform_override"] = "Off: turned off by EximFlow"
AI_OVERRIDE: Final[dict[str, str]] = {
    "audit_set": "EximFlow turned AI, or some AI features, off for this workspace",
    "audit_cleared": "EximFlow removed its AI override for this workspace",
}
EVENT_LINES["workspace.ai_override_changed"] = "EximFlow changed this workspace's AI settings"
SUBJECT_LABELS["ai_override"] = "AI override"

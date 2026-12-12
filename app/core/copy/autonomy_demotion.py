"""#30 autonomy demotion (ADR 0459)

Moved from `app/core/copy.py` by #799; unchanged."""

from __future__ import annotations

from typing import Final

from app.core.copy.base import (
    ACTIVITY,
    APPROVAL_ERRORS,
    NOTIFICATION_KIND_LABELS,
    NOTIFICATION_TEXT,
    ROUTE_REASON_LABELS,
)
from app.core.copy.web_push_notifications import NOTIFICATION_PUSH_TEXT

ROUTE_REASON_LABELS.update(
    {
        "policy_daily_cap": (
            "It reached today's limit for running on its own, so a person checks it."
        ),
        "workspace_daily_cap": (
            "Your workspace reached today's limit for actions run on their own, so a person "
            "checks it."
        ),
        "anomaly_hold": (
            "Far more ran on its own today than usual, so a person checks this one first."
        ),
    }
)
NOTIFICATION_KIND_LABELS["automation_demoted"] = "Automations set back to always ask"
NOTIFICATION_TEXT["automation_demoted"] = {
    "title": "{automation} now always asks first",
    "body": "{action} · {why}",
}
NOTIFICATION_KIND_LABELS["autonomy_digest"] = "Summary of what ran on its own"
NOTIFICATION_TEXT["autonomy_digest"] = {
    "title": "What ran on its own: {count}",
    "body": "{period}",
}
NOTIFICATION_PUSH_TEXT["automation_demoted"] = {
    "title": "EximFlow",
    "body": "An automation now always asks first",
}
NOTIFICATION_PUSH_TEXT["autonomy_digest"] = {
    "title": "EximFlow",
    "body": "Your summary of what ran on its own",
}
ACTIVITY["approval_reported_wrong"] = "Reported wrong: {summary}"
ACTIVITY["automation_demoted"] = '{automation}: "{action}" now always asks first ({why})'
APPROVAL_ERRORS["not_automatic"] = (
    "Only something that ran on its own can be reported here. Reject or edit it instead."
)
APPROVAL_ERRORS["already_reported"] = "This was already reported as wrong."
# Why a policy was lowered (`DemotionReason`), in the activity line and the notification.
DEMOTION_REASON_LABELS: Final[dict[str, str]] = {
    "critical_error": "reported wrong",
    "scan_blocked": "the safety check stopped a message",
    "gate_reset": "reset when autonomy checks started",
}

"""#55 support requests

Moved from `app/core/copy.py` by #799; unchanged."""

from __future__ import annotations

from typing import Final

SUPPORT: Final[dict[str, str]] = {
    "audit_summary": "Sent a support request {reference}.",
    "email_subject": "[{reference}] {kind} from {workspace}",
    "email_summary": "Support request {reference}",
    "kind_labels_error_report": "Error report",
    "kind_labels_question": "Question",
    "kind_labels_feedback": "Feedback",
    "email_body": (
        "Support request {reference} ({kind})\n"
        "\n"
        "Workspace: {workspace} ({tenant_id})\n"
        "From: {email} ({user_id})\n"
        "Page: {page}\n"
        "Error reference: {error_reference}\n"
        "\n"
        "{message}\n"
    ),
    "none_given": "(none)",
    "workspace_not_found": "We could not find your workspace. Sign in again and retry.",
}


# copy.py wrapped every group defined before #338's block for localisation there; each of those
# modules wraps its own groups, so later modules import the wrapped objects (#799).
from app.core.localization import localize_groups  # noqa: E402

localize_groups(globals())

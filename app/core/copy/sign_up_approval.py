"""#713 sign-up approval (ADR 0705)

Moved from `app/core/copy.py` by #799; unchanged."""

from __future__ import annotations

from typing import Final

from app.core.copy.base import EVENT_LINES

SIGNUP_APPROVAL: Final[dict[str, str]] = {
    "not_found": "Workspace not found.",
    "not_pending": "This sign-up is not waiting for approval.",
    "approved_line": "Sign-up approved by EximFlow",
    "declined_line": "Sign-up declined by EximFlow",
    "welcome_subject": "Your EximFlow workspace is ready",
    "welcome_body": (
        "Hello,\n\n"
        "Your EximFlow workspace {workspace} is ready.\n\n"
        "Free during early access, with 1,500 AI credits a month.\n\n"
        "Sign in to start: {url}\n\n"
        "The EximFlow team"
    ),
    "welcome_summary": "Workspace ready: {workspace}",
    "decline_subject": "About your EximFlow sign-up",
    "decline_body": (
        "Hello,\n\n"
        "Thank you for your interest in EximFlow. We are not able to open the workspace "
        "{workspace} for you.\n\n"
        "Reason: {reason}\n\n"
        "The workspace will be closed and its data deleted after {days} days. If you think "
        "this is a mistake, write to us at {support}.\n\n"
        "The EximFlow team"
    ),
    "decline_summary": "Sign-up declined: {workspace}",
}
EVENT_LINES.update(
    {
        "workspace.signup_approved": "Sign-up approved by EximFlow",
        "workspace.signup_declined": "Sign-up declined by EximFlow",
    }
)

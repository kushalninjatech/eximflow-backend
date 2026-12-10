"""#714 platform holds (ADR 0704): what members of a held workspace see, and the 403 detail

Moved from `app/core/copy.py` by #799; unchanged."""

from __future__ import annotations

from typing import Final

from app.core.copy.base import EVENT_LINES

WORKSPACE_HOLD: Final[dict[str, dict[str, str]]] = {
    "pending_approval": {
        "title": "We're reviewing your sign-up",
        "message": (
            "Thanks for signing up. We'll email you as soon as your workspace is ready, usually "
            "within one working day."
        ),
        "refused": "Your workspace is waiting for approval.",
        "held": "Sign-up placed under review by EximFlow",
        "released": "Sign-up review finished by EximFlow",
    },
    "suspended": {
        "title": "This workspace is paused",
        "message": "Your data is safe. Contact us to find out more and to get it working again.",
        "refused": "This workspace is paused by EximFlow.",
        "held": "Workspace paused by EximFlow",
        "released": "Workspace resumed by EximFlow",
    },
    "declined": {
        "title": "We couldn't approve this sign-up",
        "message": "Contact us if you think this is a mistake. Your workspace will be closed.",
        "refused": "This sign-up was not approved.",
        "held": "Sign-up not approved by EximFlow",
        "released": "Sign-up decision withdrawn by EximFlow",
    },
}
WORKSPACE_HOLD_NONE: Final[dict[str, str]] = {
    "title": "Your workspace is ready",
    "message": "Everything is working as usual.",
}
# Who the tenant's audit says put the hold on or lifted it: never the operator's identity.
WORKSPACE_HOLD_ACTOR: Final = "EximFlow"
WORKSPACE_HOLD_ERRORS: Final[dict[str, str]] = {
    "not_found": "Workspace not found.",
    "already_held": "This workspace is already on hold.",
    "not_held": "This workspace doesn't have that hold.",
}
EVENT_LINES.update(
    {
        "workspace.held": "Workspace put on hold by EximFlow",
        "workspace.released": "Workspace hold lifted by EximFlow",
    }
)

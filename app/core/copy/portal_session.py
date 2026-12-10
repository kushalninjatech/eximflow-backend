"""#182 portal session (ADR 0410 §5)

Moved from `app/core/copy.py` by #799; unchanged."""

from __future__ import annotations

from typing import Final

from app.core.copy.base import EVENT_LINES

PORTAL: Final[dict[str, str]] = {
    "sign_in_required": "Sign in to the portal to continue.",
    # One neutral message for every refused portal sign-in (ADR 0410 §5).
    "not_invited": "This sign-in has no portal access. Ask your contact for an invitation.",
    "access_suspended": "Your portal access is paused. Ask your contact to restore it.",
    "workspace_required": "Choose which company's portal to open.",
    "workspace_suspended": "This workspace is suspended.",
    "sign_in_unavailable": "We couldn't confirm your sign-in just now. Try again in a minute.",
    "activated": "{name} signed in to the portal for the first time",
}
EVENT_LINES.update({"external_user.activated": "Outside person signed in to the portal"})

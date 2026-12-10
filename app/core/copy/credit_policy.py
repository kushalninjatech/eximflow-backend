"""#741 credit policy

Moved from `app/core/copy.py` by #799; unchanged."""

from __future__ import annotations

from typing import Final

AI_CREDIT_POLICY: Final[dict[str, str]] = {
    "override_not_found": "This workspace uses the platform defaults; there is no override to remove.",
    "rate_exists": "A rate for {meter} already starts at {effective_from}.",
    "rate_in_past": "A new rate can start now or later, never in the past.",
    "rate_too_far_ahead": "A new rate can start at most {days} days from now.",
    "workspace_not_found": "We could not find that workspace.",
    "grant_top_up_reason": "Early access monthly credits (raised this month)",
    "audit_override_set": "AI credit policy override saved",
    "audit_override_cleared": "AI credit policy override removed: platform defaults apply",
}

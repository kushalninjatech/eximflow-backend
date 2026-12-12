"""#707 early access plan

Moved from `app/core/copy.py` by #799; unchanged."""

from __future__ import annotations

from typing import Final

EARLY_ACCESS: Final[dict[str, str]] = {
    "plan_name": "Early access",
    "grant_reason": "Early access monthly credits",
    "audit_subscription_started": "Plan started: {plan}",
}

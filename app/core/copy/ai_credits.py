"""#706 AI credits (ADR 0702): notices (kind `ai_allowance`), refusals and audit summaries

Moved from `app/core/copy.py` by #799; unchanged."""

from __future__ import annotations

from typing import Final

AI_CREDITS: Final[dict[str, str]] = {
    "name": "AI credits",
    "unit": "credits left",
    "state_low": "running low",
    "state_exhausted": "used up",
    "state_topped_up": "credits added",
    "low": "AI credits are running low: {balance} left of {credited} this month.",
    "exhausted": (
        "AI credits are used up. AI features are paused until more credits are added; you can "
        "keep working by hand."
    ),
    "topped_up": "{amount} AI credits were added. Balance: {balance}.",
    "amount_invalid": (
        "Enter an amount of credits with at most 4 decimal places: more than 0 and at most "
        "1,000,000 for a grant or top-up, not 0 for an adjustment."
    ),
    "would_go_negative": "This would take the AI credit balance below 0 (it is {balance}).",
    "audit_grant": "AI credits: {amount} granted",
    "audit_top_up": "AI credits: {amount} added",
    "audit_adjustment": "AI credits: balance adjusted by {amount}",
    "audit_expiry": "AI credits: {amount} unused credits expired",
}

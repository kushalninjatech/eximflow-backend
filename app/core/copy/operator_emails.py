"""#712 operator emails

Moved from `app/core/copy.py` by #799; unchanged."""

from __future__ import annotations

from typing import Final

OPERATOR_MAIL: Final[dict[str, str]] = {
    "signup_subject": "New sign-up: {name} ({country})",
    "signup_summary": "New sign-up: {name}",
    "signup_body": (
        "A new workspace signed up.\n"
        "Name: {name}\n"
        "Country: {country} · Currency: {currency} · Trade: {trade}\n"
        "Created: {created} · Status: {status}\n"
        "Signed up from: {domain}\n"
        "Open the platform console: /ops\n"
    ),
    "status_active": "active",
    "status_pending": "pending approval",
    "digest_subject": "EximFlow weekly: {signups} sign-ups, {credits} credits used, ${cost} AI cost",
    "digest_summary": "Weekly platform digest {week}",
    "digest_head": "EximFlow weekly digest, {start} to {end} (UTC)\n",
    "digest_totals": (
        "Workspaces: {workspaces} · New sign-ups: {signups} · Active in the last 7 days: "
        "{active}\n"
        "AI credits used: {credits} · AI cost: ${cost}\n"
        "Open top-up requests: {requests}\n"
    ),
    "digest_empty": "No activity recorded this week.\n",
    "digest_none": "None.",
    "digest_top": "Top workspaces by AI credits used",
    "digest_stalled": "Stalled onboarding",
    "digest_near_zero": "Near zero credits",
    "digest_exhausted": "Out of credits",
    "digest_inactive": "Inactive for 7 days or more",
    "digest_more": "... and {count} more",
    "digest_footer": "Open the platform console: /ops\n",
}

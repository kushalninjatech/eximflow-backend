"""#710 AI credits for the workspace

Moved from `app/core/copy.py` by #799; unchanged."""

from __future__ import annotations

from typing import Final

AI_CREDIT_ENTRY_KIND_LABELS: Final[dict[str, str]] = {
    "grant": "Monthly grant",
    "top_up": "Credits added",
    "usage": "AI usage",
    "adjustment": "Adjustment",
    "expiry": "Unused credits expired",
}

AI_CREDIT_REQUESTS: Final[dict[str, str]] = {
    "not_enabled": "This workspace is not on AI credits.",
    "request_open": "You already have a credit request open. The EximFlow team will reply soon.",
    "request_not_found": "That credit request was not found.",
    "request_blank": "Tell us why you need more credits.",
    "email_subject": "AI credits request {reference} from {workspace}",
    "email_body": (
        "Reference: {reference}\n"
        "Workspace: {workspace} ({tenant_id})\n"
        "Member: {email} ({user_id})\n"
        "Balance: {balance}\n"
        "Credits this cycle: {cycle_credited}\n"
        "Used this cycle: {used}\n"
        "Reason: {reason}\n"
        "\nResolve it in the platform console: /ops/credits\n"
    ),
    "email_summary": "AI credits request {reference}",
    "audit_summary": "Asked for more AI credits ({reference})",
}

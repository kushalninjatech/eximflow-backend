"""Every display string the API returns lives here, so wording is reviewable in one place.

Product voice (see the prototype's wording rules): never "agent"; say "AI",
"Suggested by AI", or the automation's job name. Verb-first actions.
Keys are stable; values are English and will move to i18n catalogues.
"""

from __future__ import annotations

from typing import Final

AUTOMATION_NAMES: Final[dict[str, str]] = {
    "smart_inbox": "Smart inbox",
    "document_reading": "Document reading",
    "document_check": "Document check",
    "document_drafting": "Document drafting",
    "follow_ups": "Follow-ups",
    "freight_quotes": "Freight quotes",
    "live_tracking": "Live tracking",
    "collections": "Collections",
}

LABELS: Final[dict[str, str]] = {
    "suggested_by_ai": "Suggested by AI",
    "read_by_ai": "Read by AI",
    "ai_analysis": "AI analysis",
    "not_stated": "Not stated",
    "sent_for_you": "Sent for you",
}

HEALTH: Final[dict[str, str]] = {
    "ok": "All systems working",
    "degraded": "Some systems are not responding",
}

REFERENCE: Final[dict[str, str]] = {
    "port_not_found": "We couldn't find a port with that UN/LOCODE.",
    "bad_cursor": "This page link is no longer valid. Reload the list.",
}

INTEGRATIONS: Final[dict[str, str]] = {
    "gmail": "Gmail",
    "gmail_description": "Read and send email from a Google Workspace or Gmail mailbox.",
    "outlook": "Outlook",
    "outlook_description": "Read and send email from a Microsoft 365 or Outlook mailbox.",
    "whatsapp": "WhatsApp Business",
    "whatsapp_description": (
        "Receive messages sent or forwarded to your business number. WhatsApp can't read "
        "personal chats or groups: forward what matters to the business number."
    ),
    "not_configured": "This connection isn't available yet. Contact support to turn it on.",
    "not_connected": "Connect this app first.",
}

RISK: Final[dict[str, str]] = {
    "lookalike_domain": "Sender's address looks like a known contact's, but isn't",
    "bank_detail_change": "Asks to pay a new bank account",
    "urgency_pressure": "Pushes for urgent action",
    "risky_attachment": "Attachment could be harmful",
    "held": "Held for review: no automation will act on this until someone checks it",
}

INBOX: Final[dict[str, str]] = {
    "thread_not_found": "We couldn't find that conversation.",
    "message_not_found": "We couldn't find that message.",
    "body_missing": "The text of this message isn't available.",
}

IMPORTS: Final[dict[str, str]] = {
    "not_found": "We couldn't find that import.",
    "too_large": "This file is too large. Upload a file under {limit_mb} MB.",
    "too_many_rows": "This file has more than {limit} rows. Split it into smaller files.",
    "too_many_columns": "This file has more than {limit} columns.",
    "unsupported_type": "Upload an Excel (.xlsx) or CSV file.",
    "empty": "This file has no rows to import.",
    "unreadable": "We couldn't read this file. Save it as .xlsx or CSV and try again.",
    "already_done": "This import has already been completed.",
    "unknown_column": "Column {column} isn't in this file.",
    "field_not_allowed": "{field} can't be imported as part of {kind}.",
    "missing_required": "Map a column to {fields} before importing.",
    "mapped_summary": "Mapped {mapped} of {total} columns",
    "ambiguous_one": "'{header}' is ambiguous",
    "ambiguous_many": "{count} columns are ambiguous",
    "suggested_by_ai": "Suggested by AI",
}


def all_strings() -> list[str]:
    return [
        *AUTOMATION_NAMES.values(),
        *LABELS.values(),
        *HEALTH.values(),
        *REFERENCE.values(),
        *INTEGRATIONS.values(),
        *RISK.values(),
        *INBOX.values(),
        *IMPORTS.values(),
    ]

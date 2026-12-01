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
    "purser": "Purser",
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


# ---------------------------------------------------------------- approvals and automations

ACTION_LABELS: Final[dict[str, str]] = {
    "send_message": "Send a message",
    "send_reminder": "Send a reminder",
    "send_document": "Send a document",
    "send_buyer_update": "Send a shipment update to the buyer",
    "request_amendment": "Request a correction",
    "send_payment_reminder": "Send a payment reminder",
    "submit_shipping_instructions": "Submit shipping instructions",
    "finalize_document": "Finalize a document",
    "select_freight_quote": "Choose a freight quote",
    "move_money": "Move money",
    "change_bank_details": "Change bank details",
    "government_filing": "File with a government system",
    "accept_lc_amendment": "Accept an LC amendment",
    "change_buyer_commitment": "Change price, quantity or dates agreed with the buyer",
    "delete_data": "Delete data",
}

RECIPIENT_CLASS_LABELS: Final[dict[str, str]] = {
    "regular_forwarder": "Forwarders and logistics partners",
    "customer": "Customers",
    "supplier": "Suppliers",
    "bank": "Banks",
    "government": "Government systems",
    "new_recipient": "New recipients",
    "other": "Internal",
}

LEVEL_LABELS: Final[dict[str, str]] = {
    "always_ask": "Always ask",
    "ask_if_unsure": "Ask if unsure",
    "act_then_tell": "Act, then tell me",
}

APPROVAL_STATUS_LABELS: Final[dict[str, str]] = {
    "pending": "Waiting for you",
    "approved": "Approved",
    "edited_and_approved": "Edited and approved",
    "rejected": "Rejected",
    "expired": "Expired",
    "cancelled": "Undone",
}

ROUTE_REASON_LABELS: Final[dict[str, str]] = {
    "never_automatic": "This always needs a person's approval.",
    "first_contact": "This is the first message to this recipient.",
    "sensitive_recipient": "Messages to this recipient always need approval.",
    "risk_flags": "Suggested by AI, with something to check first.",
    "no_policy": "You haven't allowed this to run on its own.",
    "policy_mismatch": "You haven't allowed this to run on its own.",
    "always_ask": "You asked to approve these yourself.",
    "low_confidence": "The AI isn't sure enough to do this on its own.",
    "conditions_not_met": "This falls outside what you allowed to run on its own.",
    "policy_allows": "Done for you, as you allowed.",
}

SCAN_FINDING_LABELS: Final[dict[str, str]] = {
    "other_customer_price": "Mentions a price quoted to another customer",
    "bank_details_to_non_bank": "Contains bank details, and the recipient isn't a bank",
    "unexpected_link": "Contains a link to an unknown website",
    "injected_instructions": "Contains text that reads like instructions to the AI",
    "copied_instructions": "Copies instructions from the message it replies to",
    "first_contact": "First message to this recipient",
    "scan_blocked": "Blocked by the outbound check",
}

LEVEL_SUGGESTIONS: Final[dict[str, str]] = {
    "raise": 'You approved the last {count} without changes. Let it run as "{level}"?',
    "lower": 'You rejected the last one. Switch to "{level}"?',
}

ACTIVITY: Final[dict[str, str]] = {
    "approval_created": "Suggested by AI: {summary}",
    "approval_auto": "Done for you: {summary}",
    "approval_approved": "Approved: {summary}",
    "approval_rejected": "Rejected: {summary}",
    "approval_expired": "Expired before anyone decided: {summary}",
    "approval_undone": "Undone: {summary}",
    "policy_updated": '{automation} now set to "{level}" for {action}',
    "message_sent": "Sent: {summary}",
    "message_failed": "Couldn't send: {summary}",
}

APPROVAL_ERRORS: Final[dict[str, str]] = {
    "not_found": "Approval not found.",
    "already_decided": "Someone already decided this one. Reload to see what happened.",
    "expired": "This approval expired before it was decided.",
    "over_limit": "This is above your approval limit. Ask someone with a higher limit.",
    "limit_currency": "Your approval limit is in another currency. Ask someone who can approve {currency}.",
    "allow_similar_role": "Only an owner or admin can allow this to run on its own.",
    "allow_similar_never": "This kind of action always needs a person's approval.",
    "blocked": "This can't be sent as it is: {reasons}. Edit it first.",
    "edit_not_allowed": "These details can't be edited here: {fields}.",
    "recipient_gone": "The recipient is no longer in your contacts. Reject this and draft it again.",
    "recipient_no_address": "{name} has no {channel} address in your contacts.",
    "outbox_not_found": "Nothing to undo.",
    "undo_closed": "Too late to undo: it has already been sent or the undo window has closed.",
    "policy_not_allowed": "This can't be set to run on its own: {reason}",
    "automation_unknown": "Unknown automation.",
    "action_not_in_automation": "{automation} doesn't do this kind of action.",
}

OUTBOX_ERRORS: Final[dict[str, str]] = {
    "quiet_hours": "Waiting for the recipient's working hours.",
    "rate_limited": "Waiting: many messages to this recipient recently.",
    "recipient_changed": "Not sent: the recipient's contact details changed after approval.",
    "blocked": "Not sent: the outbound check found a problem.",
    "no_handler": "Not sent: nothing can carry out this kind of action yet.",
    "rate_limiter_down": "Waiting: send limits can't be checked right now.",
}


def all_strings() -> list[str]:
    return [
        *AUTOMATION_NAMES.values(),
        *LABELS.values(),
        *HEALTH.values(),
        *REFERENCE.values(),
        *ACTION_LABELS.values(),
        *RECIPIENT_CLASS_LABELS.values(),
        *LEVEL_LABELS.values(),
        *APPROVAL_STATUS_LABELS.values(),
        *ROUTE_REASON_LABELS.values(),
        *SCAN_FINDING_LABELS.values(),
        *LEVEL_SUGGESTIONS.values(),
        *ACTIVITY.values(),
        *APPROVAL_ERRORS.values(),
        *OUTBOX_ERRORS.values(),
    ]

"""#124 owner channel on WhatsApp: linking, preferences and alert texts."""

from __future__ import annotations

from typing import Final

from app.core.copy.base import OUTBOX_KIND_LABELS, TIMER_KIND_LABELS

OWNER_WHATSAPP: Final[dict[str, str]] = {
    "unavailable": "WhatsApp alerts aren't available yet.",
    "link_started": "Sent a WhatsApp link code to {address}",
    "linked": "Linked WhatsApp number {address}",
    "unlinked": "Unlinked WhatsApp number {address}",
    "relinked": "Changed the linked WhatsApp number; phone approvals pause for 24 hours",
    "preferences_set": "Changed WhatsApp alert choices",
    "too_many_codes": "Too many codes asked for. Try again in {seconds} seconds.",
    "too_many_attempts": "Too many wrong codes. Ask for a new code.",
    "code_invalid": "That code isn't right. Check the WhatsApp message and try again.",
    "code_expired": "That code has expired. Ask for a new one.",
    "no_code": "Ask for a code first.",
    "number_taken": "This number is already linked to another account.",
    "not_linked": "No WhatsApp number is linked.",
    "quiet_hours_pair": "Give both the start and the end of quiet hours, or neither.",
    "timezone_unknown": "That time zone isn't known.",
    "kind_unknown": "Unknown alert kind: {kind}.",
    "alert_text": "EximFlow: {title}",
    "alert_text_body": "EximFlow: {title}\n{body}",
}

OWNER_WHATSAPP_ALERT_KIND_LABELS: Final[dict[str, str]] = {
    "approval_waiting": "Approvals waiting for you",
    "deadline_alert": "Cut-offs, overdue payments and expiries",
    "held_thread": "Conversations held for you",
    "demotion": "Automations moved back to asking first",
    "digest": "Summary of what ran on its own",
}

OUTBOX_KIND_LABELS.update({"owner_whatsapp.send": "Send a WhatsApp message to a member"})
TIMER_KIND_LABELS.update({"owner_whatsapp.quiet_release": "a WhatsApp alert held for quiet hours"})


from app.core.localization import localize_groups  # noqa: E402

localize_groups(globals())

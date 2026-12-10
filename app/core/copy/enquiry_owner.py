"""#653 enquiry owner

Moved from `app/core/copy.py` by #799; unchanged."""

from __future__ import annotations

from app.core.copy.base import NOTIFICATION_KIND_LABELS, NOTIFICATION_TEXT, ORDERS
from app.core.copy.web_push_notifications import NOTIFICATION_PUSH_TEXT

NOTIFICATION_KIND_LABELS["enquiry_assigned"] = "Enquiries assigned to you"
NOTIFICATION_TEXT["enquiry_assigned"] = {"title": "{actor} gave you enquiry {record}", "body": ""}
NOTIFICATION_PUSH_TEXT["enquiry_assigned"] = {
    "title": "EximFlow",
    "body": "An enquiry was assigned to you",
}
ORDERS["owner_not_member"] = "The owner must be an active member of this workspace."
ORDERS["owner_filter_invalid"] = "The owner filter must be me, none or a member's id."

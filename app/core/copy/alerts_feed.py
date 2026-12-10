"""#651 alerts feed

Moved from `app/core/copy.py` by #799; unchanged."""

from __future__ import annotations

from typing import Final

from app.core.copy.base import NOTIFICATION_KIND_LABELS, NOTIFICATION_TEXT
from app.core.copy.web_push_notifications import NOTIFICATION_PUSH_TEXT

ALERT_KIND_LABELS: Final[dict[str, str]] = {
    "proceeds_deadline_passed": "Proceeds deadline passed",
    "proceeds_deadline_near": "Proceeds deadline near",
    "lot_expiring_unallocated": "Lot expiring with stock free",
    "registration_expiring": "Registration expiring",
    "ebrc_missing": "e-BRC missing",
    "lc_shipment_date_near": "LC shipment date near",
    "lc_presentation_closing": "LC presentation window closing",
    "lc_amendment_pending": "LC amendment pending",
    "forward_cover_maturing": "Forward cover maturing",
    "incentive_not_credited": "Incentive not credited",
    "quotation_below_margin_floor": "Quotation below margin floor",
    "documents_incomplete": "Documents incomplete",
    "scrip_expiring": "Scrip expiring",
    "incentive_unclaimed": "Incentive not claimed",
}
# Per kind a source produces; later tickets add theirs. Params are filled by the source.
ALERT_FEED: Final[dict[str, dict[str, str]]] = {
    "proceeds_deadline_passed": {
        "title": "Proceeds of {ref} were due by {date}",
        "message": "{customer} · {amount} not yet realised",
    },
    "proceeds_deadline_near": {
        "title": "Proceeds of {ref} are due by {date}",
        "message": "{customer} · {amount} not yet realised",
    },
    "lot_expiring_unallocated": {
        "title": "Lot {ref} ({product}) {verb} on {date}",
        "message": "{quantity} {unit} not allocated",
    },
    "registration_expiring": {
        "title": "{name} {number} {verb} on {date}",
        "message": "Renew it and file the new certificate.",
    },
}
ALERT_FEED_ERRORS: Final[dict[str, str]] = {
    "not_found": "That alert is no longer there.",
    "snooze_range": "Snooze for at least an hour and at most {days} days.",
    "assignee_not_member": "The assignee must be an active member of this workspace.",
    "forbidden": "You don't have permission to change this alert.",
    "snooze_one_of": "Give either `until` or `days`.",
}
ALERT_FEED_AUDIT: Final[dict[str, str]] = {
    "snoozed": "Snoozed alert {key}",
    "unsnoozed": "Brought back alert {key}",
    "assigned": "Assigned alert {key}",
}
ALERT_ACTION_LABELS: Final[dict[str, str]] = {
    "open": "Open",
    "snooze": "Snooze",
    "assign": "Assign",
}
NOTIFICATION_KIND_LABELS["alert_assigned"] = "Alerts assigned to you"
NOTIFICATION_TEXT["alert_assigned"] = {"title": "{actor} assigned you an alert", "body": "{title}"}
NOTIFICATION_PUSH_TEXT["alert_assigned"] = {
    "title": "EximFlow",
    "body": "An alert was assigned to you",
}

"""#98 web push notifications (ADR 0432)

Moved from `app/core/copy.py` by #799; unchanged."""

from __future__ import annotations

from typing import Final

# Lock screens are public: a push says only that something is waiting, never an amount, a party
# or a document number. The app shows the details after unlock. One text per notification kind.
NOTIFICATION_PUSH_TEXT: Final[dict[str, dict[str, str]]] = {
    "task_assigned": {"title": "EximFlow", "body": "A task was assigned to you"},
    "task_reminder": {"title": "EximFlow", "body": "A task is due"},
    "mention": {"title": "EximFlow", "body": "You were mentioned"},
    "approval_waiting": {"title": "EximFlow", "body": "An approval is waiting"},
    "cutoff_near": {"title": "EximFlow", "body": "A cut-off is coming up"},
    "payment_overdue": {"title": "EximFlow", "body": "A payment is overdue"},
    "shipment_alert": {"title": "EximFlow", "body": "A shipment needs attention"},
    "export_ready": {"title": "EximFlow", "body": "Your export is ready"},
    "ai_allowance": {"title": "EximFlow", "body": "An AI allowance is nearly used"},
    "expiry_reminder": {"title": "EximFlow", "body": "Something is about to expire"},
    "integration_failed": {"title": "EximFlow", "body": "An integration stopped working"},
    "access_request": {"title": "EximFlow", "body": "Someone asked for access"},
    "lead_received": {"title": "EximFlow", "body": "A new enquiry arrived"},
}
# The in-app path a tapped push opens (the notifications drawer; the app shows the details).
NOTIFICATION_PUSH_URL: Final = "/notifications"
PUSH_SUBSCRIPTION: Final[dict[str, str]] = {
    "created": "Registered a device for push notifications",
    "taken_over": "Moved a device's push notifications to another member",
    "device_in_use": "This device is already registered to another member",
    "deleted": "Removed a device from push notifications",
    "disabled": "Turned off a device's push notifications after repeated failures",
}


# copy.py wrapped every group defined before #338's block for localisation there; each of those
# modules wraps its own groups, so later modules import the wrapped objects (#799).
from app.core.localization import localize_groups  # noqa: E402

localize_groups(globals())

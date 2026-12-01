"""Messages from records and message templates (ADRs 0096, 0097): fixed value sets.

Pure data. Stored enums are mirrored by CHECK constraints in migration 0053 (ADR 0006).
"""

from __future__ import annotations

from datetime import timedelta
from enum import StrEnum
from typing import Final


class MessagePurpose(StrEnum):
    """What a message template is for (MSG-02)."""

    QUOTE_COVER = "quote_cover"
    SI_TO_FORWARDER = "si_to_forwarder"
    SHIPMENT_ADVICE = "shipment_advice"
    PAYMENT_REMINDER = "payment_reminder"
    DOCUMENT_COVER = "document_cover"
    GENERAL = "general"


class MessageChannel(StrEnum):
    EMAIL = "email"
    WHATSAPP = "whatsapp"


class OutboundStatus(StrEnum):
    """A sent message's state, read from its outbox item (never stored twice)."""

    SCHEDULED = "scheduled"  # waiting for `send_at`
    QUEUED = "queued"  # inside the undo window, or due and waiting for the dispatcher
    SENDING = "sending"
    SENT = "sent"
    FAILED = "failed"
    CANCELLED = "cancelled"  # undone


class LogDirection(StrEnum):
    OUTBOUND = "outbound"
    INBOUND = "inbound"


# WhatsApp's customer service window (Meta, verified 2026-12-01): free-form messages only within
# 24 hours of the person's last message; outside it only approved templates.
WHATSAPP_WINDOW: Final = timedelta(hours=24)
# Gmail's limit on attachments is about 25 MB encoded; keep the raw total under 20 MiB.
MAX_ATTACHMENT_BYTES: Final = 20 * 2**20
MAX_ATTACHMENTS: Final = 20
# WhatsApp files (ADR 0108): one per message, inside the 24-hour window, with the body as its
# caption. The types WhatsApp takes (Composio's WHATSAPP_UPLOAD_MEDIA, verified 2026-12-01):
# documents (PDF and Office files, up to 100 MB there; our own 20 MiB cap) and JPEG/PNG images
# (up to 5 MB), by MIME type -> (WhatsApp media type, byte limit).
WHATSAPP_CAPTION_MAX: Final = 1024
WHATSAPP_MEDIA: Final[dict[str, tuple[str, int]]] = {
    "application/pdf": ("document", MAX_ATTACHMENT_BYTES),
    "application/msword": ("document", MAX_ATTACHMENT_BYTES),
    "application/vnd.openxmlformats-officedocument.wordprocessingml.document": (
        "document",
        MAX_ATTACHMENT_BYTES,
    ),
    "application/vnd.ms-excel": ("document", MAX_ATTACHMENT_BYTES),
    "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet": (
        "document",
        MAX_ATTACHMENT_BYTES,
    ),
    "application/vnd.ms-powerpoint": ("document", MAX_ATTACHMENT_BYTES),
    "application/vnd.openxmlformats-officedocument.presentationml.presentation": (
        "document",
        MAX_ATTACHMENT_BYTES,
    ),
    "image/jpeg": ("image", 5 * 10**6),
    "image/png": ("image", 5 * 10**6),
}
# How far ahead a message can be scheduled.
MAX_SCHEDULE_DAYS: Final = 30

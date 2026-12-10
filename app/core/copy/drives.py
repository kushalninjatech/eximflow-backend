"""#332 drives: cloud drives (ADR 0418)

Moved from `app/core/copy.py` by #799; unchanged."""

from __future__ import annotations

from typing import Final

from app.core.copy.base import (
    ACTION_LABELS,
    EVENT_LINES,
    OUTBOX_KIND_LABELS,
    RECIPIENT_CLASS_LABELS,
)

DRIVES: Final[dict[str, str]] = {
    "google_drive": "Google Drive",
    "onedrive": "OneDrive",
    "dropbox": "Dropbox",
    "not_configured": "This drive isn't available yet. Contact support to turn it on.",
    "provider_unsupported": "This drive can't be connected yet.",
    "provider_unavailable": "We couldn't reach the drive. Try again in a minute.",
    "already_connected": "This drive is already connected. Disconnect it first to use another account.",
    "replaced": "Started connecting the drive again",
    "connect_started": "Started connecting {name}",
    "connected": "Connected {name}",
    "disconnected": "Disconnected {name}",
    "not_found": "Drive connection not found.",
    "not_connected": "Finish connecting this drive first.",
    "root_set": "Chose the drive folder for shipments",
    "root_not_set": "Choose the drive folder for shipments in Integrations first.",
    "folder_not_found": "We couldn't open that folder on the drive.",
    "file_unavailable": "We couldn't fetch that file from the drive.",
    "shipment_not_found": "We couldn't find that shipment.",
    "sync_requested": "Asked to save shipment {ref} to the drive",
    "synced": "Saved {count} document(s) to the drive",
    "approval_summary": "Save {count} document(s) of {ref} to {provider}",
    "approval_trigger_person": "Someone asked to save this shipment's final documents to the drive.",
    "approval_trigger_final": "A document of this shipment was finalised and the shipment keeps in sync with the drive.",
    "approval_reasoning": "Copies of final documents leave EximFlow for your {provider}.",
    "approval_if_approved": "Uploads {files} to {folder}. Nothing on the drive is changed or deleted.",
    "upload_document_unavailable": "The document can't be read any more.",
    "upload_not_final": "Only final documents are saved to the drive.",
    "upload_too_large": "The file is larger than the drive accepts from EximFlow (5 MB).",
    "upload_rejected": "The drive refused this file.",
}
ACTION_LABELS.update({"save_to_drive": "Save documents to your drive"})
RECIPIENT_CLASS_LABELS.update({"own_storage": "Your own drive"})
OUTBOX_KIND_LABELS.update({"approval.save_to_drive": "Save documents to your drive"})
EVENT_LINES.update(
    {
        "drive.connected": "Drive connected",
        "drive.disconnected": "Drive disconnected",
        "drive.synced": "Saved {uploaded} document(s) to the drive",
    }
)


# copy.py wrapped every group defined before #338's block for localisation there; each of those
# modules wraps its own groups, so later modules import the wrapped objects (#799).
from app.core.localization import localize_groups  # noqa: E402

localize_groups(globals())

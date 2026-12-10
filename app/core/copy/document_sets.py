"""#285 document sets (ADR 0357)

Moved from `app/core/copy.py` by #799; unchanged."""

from __future__ import annotations

from typing import Final

from app.core.copy.base import DOCUMENT_TYPES, EVENT_LINES, SUBJECT_LABELS

DOCUMENT_SETS: Final[dict[str, str]] = {
    "not_found": "Document set not found.",
    "archived": "This document set is archived. Restore it before changing, merging or sending it.",
    "shipment_not_found": "We couldn't find that shipment, or it's archived.",
    "document_foreign": (
        "Every document in a set must be a live, current document of the set's shipment "
        "(not another set's merged file). {count} of them aren't."
    ),
    "document_cost_bearing": (
        "Documents that show supplier costs can't be in a document set. {count} of them do."
    ),
    "item_duplicate": "Each document can be in a set only once.",
    "lc_not_found": "We couldn't find that letter of credit.",
    "recipient_not_found": "We couldn't find that recipient among your active parties.",
    "has_drafts": (
        "A bank presentation needs finalised documents. Finalise these first: {documents}."
    ),
    "item_outdated": (
        "These documents were archived or replaced by a newer version since they were added: "
        "{documents}. Update the set first."
    ),
    "item_not_pdf": "Only PDF documents can be merged. These aren't PDFs: {documents}.",
    "merge_failed": "We couldn't merge the documents: {detail}",
    "pdf_unavailable": "We couldn't make the cover page: PDF rendering isn't available right now.",
    "not_merged": (
        "Merge the set before sending it: it hasn't been merged, or it changed since it was."
    ),
    "channel_unavailable": "Document sets can't be sent through {channel} yet.",
    "created": "Created document set {name}",
    "updated": "Updated document set {name}",
    "merged": "Merged document set {name} into one PDF",
    "sent": "Sent document set {name} to {party}",
    "archived_audit": "Archived document set {name}",
    "send_subject": "{name} - shipment {ref}",
    "send_body": "Hello,\n\nPlease find attached {name} for shipment {ref}: {documents}.{note}",
    "send_note": "\n\n{note}",
    # Cover page
    "cover_title": "Document set",
    "cover_shipment": "Shipment",
    "cover_purpose": "Purpose",
    "cover_lc": "Letter of credit",
    "cover_recipient": "For",
    "cover_no": "No.",
    "cover_document": "Document",
    "cover_number": "Number",
    "cover_originals": "Originals",
    "cover_copies": "Copies",
    "cover_pages": "Pages",
    "cover_footer": (
        "Each document is included once. Print the originals and copies shown for each."
    ),
}
DOCUMENT_SET_PURPOSES: Final[dict[str, str]] = {
    "bank_presentation": "Bank presentation",
    "buyer": "Buyer",
    "customs_broker": "Customs broker",
    "insurer": "Insurer",
    "other": "Other",
}
DOCUMENT_TYPES.update({"DOCUMENT_SET": "Document set"})
SUBJECT_LABELS.update({"document_set": "Document set"})
EVENT_LINES.update(
    {
        "document_set.created": "Document set {name} created",
        "document_set.updated": "Document set {name} changed",
        "document_set.merged": "Document set {name} merged into one PDF",
        "document_set.sent": "Document set {name} sent",
        "document_set.archived": "Document set {name} archived",
    }
)


# copy.py wrapped every group defined before #338's block for localisation there; each of those
# modules wraps its own groups, so later modules import the wrapped objects (#799).
from app.core.localization import localize_groups  # noqa: E402

localize_groups(globals())

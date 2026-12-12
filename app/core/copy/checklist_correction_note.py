"""#702 checklist correction note

Moved from `app/core/copy.py` by #799; unchanged."""

from __future__ import annotations

from app.core.copy.base import CUSTOMS

CUSTOMS["correction_note_summary"] = "Corrections to the customs checklist v{version} for {ref}"
CUSTOMS["correction_note_greeting"] = "Dear {name},"
CUSTOMS["correction_note_intro"] = (
    "Please correct the customs checklist v{version} for shipment {ref}:"
)
CUSTOMS["correction_note_line"] = (
    "{n}. {field}: your checklist shows {found}; it should be {expected}."
)
CUSTOMS["correction_note_blank"] = "(blank)"
CUSTOMS["correction_note_see_note"] = "(see note)"
CUSTOMS["correction_note_signoff"] = "Regards,"
CUSTOMS["correction_note_trigger"] = "Checklist v{version} returned with {count} correction(s)"
CUSTOMS["correction_note_reasoning"] = (
    "A person returned the broker's checklist with corrections. The note lists them as they "
    "were entered; no one has written new wording."
)
CUSTOMS["correction_note_if_approved"] = (
    "The note and the checklist are sent to {broker} by {channel}. Nothing else changes."
)
CUSTOMS["correction_note_audit"] = "{ref}: correction note for checklist v{version} drafted"
CUSTOMS["checklist_not_returned"] = (
    "Only a checklist that was returned with corrections can have a correction note."
)
CUSTOMS["broker_missing"] = "Choose the customs broker on this job before drafting a note."
CUSTOMS["broker_contact_missing"] = (
    "The customs broker has no email or WhatsApp contact. Add one to send the note."
)
CUSTOMS["correction_note_too_long"] = "The note is too long to send. Shorten the corrections."

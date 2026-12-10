"""#94 Draft with AI

Moved from `app/core/copy.py` by #799; unchanged."""

from __future__ import annotations

from typing import Final

AI_DRAFTS: Final[dict[str, str]] = {
    "kind_quotation": "Quotation",
    "kind_party": "Customer or supplier",
    "kind_contact": "Contact",
    "source_required": "Pick an email, a document or paste the text to draft from.",
    "subject_unsupported": "Draft with AI isn't available for this kind of record.",
    "message_not_found": "Message not found.",
    "document_not_ready": "The document is still being prepared. Try again in a moment.",
    "document_no_text": "No readable text was found in this document. Fill in the form by hand.",
    "draft_failed": "The form could not be drafted from this source. Fill it in by hand.",
    "draft_deferred": "Drafting is busy right now. Try again in a few minutes.",
    "not_found": "Draft not found.",
    "already_decided": "This draft's outcome has already been recorded.",
    "outcome_invalid": (
        "List each field once, in kept or changed, and no more fields than were drafted."
    ),
    "source_message": "{channel} from {sender}, {date}",
    "channel_email": "Email",
    "channel_whatsapp": "WhatsApp",
    "unknown_sender": "unknown sender",
    "source_document": "{filename}, page {page}",
    "source_text": "Pasted text",
    "source_enquiry": "Enquiry {ref}",
    "source_enquiry_notes": "Enquiry {ref} notes",
    "source_price_list": "Price list {ref} · {name}",
    "price_source_price_list": "Price list",
}
AI_DRAFT_FIELDS: Final[dict[str, str]] = {
    "customer_id": "Customer",
    "requirement_id": "Enquiry",
    "currency": "Currency",
    "incoterm": "Incoterm",
    "incoterm_place": "Incoterm place",
    "valid_until": "Valid until",
    "payment_terms": "Payment terms",
    "product_id": "Product",
    "description": "Description",
    "quantity": "Quantity",
    "unit": "Unit",
    "packing": "Packing",
    "unit_price": "Unit price",
    "price_source": "Price source",
    "price_source_ref": "Price source",
    "legal_name": "Legal name",
    "display_name": "Display name",
    "country": "Country",
    "website": "Website",
    "tax_id_type": "Tax id type",
    "tax_id_value": "Tax id",
    "email_domain": "Email domain",
    "name": "Name",
    "title": "Title",
    "email": "Email",
    "phone": "Phone",
    "whatsapp": "WhatsApp",
}
AI_DRAFT_MISSING: Final[dict[str, str]] = {
    "not_stated": "Not in the source",
    "evidence_not_found": "Quote not found in the source",
    "invalid_value": "Not a valid value",
    "no_catalogue_match": "No matching product in the catalogue",
    "no_list_price": "No price list price",
    "tax_id_invalid": "Tax id is not valid for the country",
}

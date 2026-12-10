"""#235 supplier rfqs

Moved from `app/core/copy.py` by #799; unchanged."""

from __future__ import annotations

from typing import Final

from app.core.copy.base import EVENT_LINES, SUBJECT_LABELS

SUPPLIER_RFQS: Final[dict[str, str]] = {
    "rfq_not_found": "We couldn't find that request for quotation.",
    "product_not_found": "We couldn't find that product in this workspace.",
    "supplier_not_found": "We couldn't find that supplier in this workspace.",
    "not_a_supplier": "{name} isn't a supplier. Add the supplier role to ask them for a quote.",
    "quote_not_found": "We couldn't find that quote on this request.",
    "amount_positive": "A quoted price must be more than zero.",
    "unknown_currency": "That currency isn't one we can quote in. Use a three-letter code like USD.",
    "supplier_not_invited": "That supplier wasn't asked for a quote on this request.",
    "supplier_no_contact": "{name} has no contact with an email address, so we can't ask for a quote.",
    "not_editable": "This request is {status} and can't change any more.",
    "rfq_not_draft": "Only a draft request can be changed or sent.",
    "rfq_not_sent": "Send the request before recording quotes.",
    "invalid_transition": "A request that is {status} can't be moved to {to}.",
    "reason_required": "Say why you are cancelling this request.",
    "created": "Created request for quotation {ref}",
    "updated": "Changed request for quotation {ref}",
    "sent": "Asked {count} supplier(s) for a quote on {ref}",
    "quote_added": "Recorded a quote from {supplier} on {ref}",
    "quote_replaced": "Replaced the quote from {supplier} on {ref}",
    "awarded": "Awarded {ref} to {supplier}",
    "status_changed": "Request {ref} moved from {status} to {to}",
    "approval_cancelled": "The request for quotation was cancelled before this was sent.",
    "message_subject": "Request for quotation {ref}: {product}",
    "message_body": (
        "Dear {name},\n\n"
        "Please send us your best price for {quantity} {unit} of {product} (our reference "
        "{ref}).{needed}\n\n"
        "Please include the price per {unit} and its currency, the Incoterm, the lead time and "
        "how long the price is valid.\n\nThank you."
    ),
    "message_needed": " We need it by {date}.",
    "message_reasoning": "A person asked suppliers for a price on this product and quantity.",
    "message_if_approved": "Sends the request for quotation to {name}.",
    "po_notes": "From request for quotation {ref}.",
}
SUPPLIER_RFQ_EVENTS: Final[dict[str, str]] = {
    "supplier_rfq.created": "Request for quotation created",
    "supplier_rfq.updated": "Request for quotation changed",
    "supplier_rfq.sent": "Request for quotation sent for approval",
    "supplier_rfq.quote_added": "Supplier quote recorded",
    "supplier_rfq.awarded": "Request for quotation awarded",
    "supplier_rfq.cancelled": "Request for quotation cancelled",
    "supplier_rfq.closed": "Request for quotation closed",
}
SUBJECT_LABELS.update({"supplier_rfq": "Request for quotation"})
# The activity feed reads `EVENT_LINES`, not a payload label.
EVENT_LINES.update(SUPPLIER_RFQ_EVENTS)


# copy.py wrapped every group defined before #338's block for localisation there; each of those
# modules wraps its own groups, so later modules import the wrapped objects (#799).
from app.core.localization import localize_groups  # noqa: E402

localize_groups(globals())

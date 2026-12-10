"""#83 sales desk (ADR 0456 "Sales desk (#83)")

Moved from `app/core/copy.py` by #799; unchanged."""

from __future__ import annotations

from typing import Final

# Each open item's title on Next steps (our wording; values from records).
DESK_SALES_ITEMS: Final[dict[str, str]] = {
    "rfq_gaps": "Enquiry {ref}: not stated yet: {fields}",
    "clarifying_question_unanswered": "Enquiry {ref}: no reply from {buyer} to our questions",
    "quotation_to_draft": "Enquiry {ref}: draft the quotation",
    "quotation_to_finish": "{quotation}: add the missing lines or prices",
    "quotation_draft_ready": "{quotation}: review it before it can be sent",
    "quotation_unsent": "{quotation}: ready to send to {buyer}",
    "quotation_emailed": "{quotation}: emailed to {buyer}; mark it sent",
    "quotation_expiring": "{quotation} valid until {date}; no reply from {buyer}",
    "counter_offer_open": "{quotation}: {buyer} sent a counter-offer",
    "po_received_to_compare": "Buyer PO for {order}: compare it with the quotation",
    "po_differences_open": "Buyer PO for {order}: {count} differences open",
}
# The enquiry fields the clarifying question asks about (the analysis' gap codes).
DESK_SALES_FIELDS: Final[dict[str, str]] = {
    "customer": "who the enquiry is from",
    "product": "the exact product you need",
    "grade": "the grade or specification",
    "quantity": "the quantity, with its unit",
    "packing": "the packing you prefer",
    "incoterm": "the delivery terms (Incoterm) and place",
    "delivery_window": "when you need the goods shipped",
    "payment_terms": "your payment terms",
    "documents_requested": "the documents you need with the shipment",
    "destination": "the destination port or city",
    "currency": "the currency for the quotation",
    "target_price": "your target price",
}
# Buyer PO difference codes as the amendment request to the buyer lists them.
DESK_SALES_PO_DIFFERENCES: Final[dict[str, str]] = {
    "currency": "the currency",
    "incoterm": "the Incoterm",
    "incoterm_place": "the Incoterm's named place",
    "payment_method": "the payment method",
    "payment_terms": "the payment terms",
    "line_not_quoted": "a line we did not quote",
    "line_not_ordered": "a quoted line missing from the PO",
    "line_product": "a product on a line",
    "line_matched_by_position": "a line we could only match by its position",
    "line_unit": "a unit of measure",
    "line_quantity": "a quantity",
    "line_price_lower": "a unit price below our quotation",
    "line_price_higher": "a unit price above our quotation",
    "line_amount": "a line amount",
    "total": "the total",
    "latest_ship_date": "the latest shipment date",
    "partial_shipment": "partial shipments",
    "transhipment": "transhipment",
    "document_not_planned": "a document we did not plan to provide",
    "document_unknown": "a document we could not identify",
    "marking": "the marking",
    "quotation_expired": "the PO date (after our quotation's validity)",
}
# What each candidate does ("does" for the selector, the next action on Next steps), the tasks
# it asks a person to do, and the messages it proposes.
DESK_SALES: Final[dict[str, str]] = {
    "no_number": "(no number)",
    "revision": "{ref} r{revision}",
    "the_buyer": "the buyer",
    "greeting": "Dear {name},",
    "greeting_plain": "Hello,",
    "sign_off": "Kind regards",
    "send_clarify": "Ask {buyer} about the missing details",
    "ask_clarify": "Ask {buyer} about the missing details yourself",
    "task_clarify": "Ask {buyer} about enquiry {ref}: {fields}",
    "wait_clarify_pending": "The clarifying question is waiting for approval",
    "clarify_subject": "Your enquiry {ref}: a few details",
    "clarify_body": (
        "Thank you for your enquiry {ref}. To prepare an accurate quotation, could you please "
        "confirm the following:\n{questions}\n\nWe will send the quotation as soon as we have "
        "these details."
    ),
    "clarify_trigger": "Enquiry {ref} doesn't say: {fields}",
    "clarify_reasoning": "These details are needed to quote accurately",
    "clarify_if_approved": "The questions are emailed to {buyer}",
    "wait_clarify": "Wait for {buyer}'s reply to our questions",
    "remind_clarify": "Remind {buyer} about our questions",
    "ask_chase": "Follow up with {buyer} yourself",
    "task_chase_clarify": "Follow up with {buyer}: no reply to our questions on enquiry {ref}",
    "clarify_reminder_subject": "Your enquiry {ref}: our questions",
    "clarify_reminder_body": (
        "We wrote to you about your enquiry {ref} with a few questions. Could you let us know "
        "the details so we can send you our quotation?"
    ),
    "clarify_reminder_trigger": "No reply to our questions on enquiry {ref} after 3 days",
    "clarify_reminder_reasoning": "The quotation waits for these details",
    "reminder_if_approved": "A reminder is emailed to {buyer}",
    "ask_draft": "Ask a person to draft the quotation",
    "task_draft": "Draft the quotation for enquiry {ref} ({buyer})",
    "task_draft_detail": (
        "Use Draft with AI or the cost sheet and the price list; prices are never filled in "
        "automatically."
    ),
    "ask_finish": "Ask a person to finish {quotation}",
    "task_finish": "Finish {quotation}: add the missing lines or prices",
    "ask_review": "Ask a person to review {quotation}",
    "task_review": "Review {quotation} before sending it",
    "task_review_detail": (
        "Check its validity date, the Incoterm's named place and the margin sign-off."
    ),
    "send_quotation": "Send {quotation} to {buyer}",
    "ask_mark_sent": "Ask a person to mark {quotation} sent",
    "task_mark_sent": "Mark {quotation} sent: its document was emailed to the buyer",
    "ask_regenerate": "Ask a person to regenerate {quotation}'s document",
    "task_regenerate": "Regenerate the document of {quotation}: it no longer matches the quotation",
    "ask_send": "Ask a person to send {quotation}",
    "task_send": "Send {quotation} to {buyer}",
    "task_send_detail": (
        "Generate the quotation document and check the buyer has a contact with an email "
        "address, then send it."
    ),
    "quotation_subject": "Quotation {quotation} for your enquiry {ref}",
    "quotation_body": (
        "Thank you for your enquiry {ref}. Please find our quotation {quotation} attached, "
        "valid until {date}."
    ),
    "quotation_trigger": "{quotation} is complete and not sent yet",
    "quotation_reasoning": "The quotation's prices and totals come from the quotation record",
    "quotation_if_approved": "{quotation} is emailed to {buyer}",
    "wait_quotation": "Wait for {buyer}'s reply to {quotation}",
    "remind_quotation": "Send {buyer} a follow-up",
    "task_chase_quotation": "Follow up with {buyer} on {quotation}",
    "quotation_reminder_subject": "Our quotation {quotation}",
    "quotation_reminder_body": (
        "We sent you our quotation {quotation}, valid until {date}. Do you have any questions, "
        "or shall we proceed?"
    ),
    "quotation_reminder_trigger": "No reply to {quotation}; it is valid until {date}",
    "quotation_reminder_reasoning": "A follow-up before the validity ends",
    "ask_counter": "Ask a person to revise {quotation}",
    "task_counter": "Revise {quotation}: {buyer} sent a counter-offer",
    "ask_compare_po": "Ask a person to compare the buyer's PO",
    "task_compare_po": "Compare the buyer's PO for {order} with the quotation",
    "ask_po_differences": "Ask a person to decide the PO differences",
    "task_po_differences": "Decide the open differences on the buyer's PO for {order}",
    "send_po_amendment": "Ask {buyer} to amend the PO",
    "po_amendment_subject": "Your purchase order for {order}",
    "po_amendment_body": (
        "Thank you for your purchase order for {order}. Before we confirm it, could you please "
        "amend the following so it matches our quotation:\n{lines}"
    ),
    "po_amendment_trigger": "{count} differences on the buyer's PO for {order} were not accepted",
    "po_amendment_reasoning": "The order can't be confirmed until the PO matches",
    "po_amendment_if_approved": "The amendment request is emailed to {buyer}",
}

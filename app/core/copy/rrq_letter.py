"""#291 rrq letter (ADR 0375)

Moved from `app/core/copy.py` by #799; unchanged."""

from __future__ import annotations

from app.core.copy.base import DOCUMENT_TYPES
from app.core.copy.realisation_requests import REALISATION_REQUEST_EVENTS, REALISATION_REQUESTS

DOCUMENT_TYPES.update({"REALISATION_REQUEST": "Letter to the bank: realisation request"})
REALISATION_REQUESTS.update(
    {
        "letter_missing": "Draft the letter to the bank first.",
        "letter_not_final": "Finalise the letter to the bank before sending it.",
        "request_not_draft": "Only a draft request can be sent; this one is {status}.",
        "bank_party_role": "{name} is not a bank. Pick a party with the bank role.",
        "bank_party_not_found": "The bank isn't in this workspace.",
        "send_summary": "Send the letter for request {ref} to {bank}",
        "send_trigger": "A team member asked to send the letter for realisation request {ref} to the bank.",
        "send_reasoning": "The letter was drafted from the request and finalised by a person.",
        "send_if_approved": "The letter goes by email to the contacts you picked at {bank}; the request becomes sent.",
        "send_subject": "{kind} request {ref}",
        "send_body": (
            "Please find attached our letter {number} regarding {kind} request {ref}."
            " We look forward to your reply."
        ),
        "letter_wrong_subject": (
            "The letter to the bank is drafted from a realisation request, and only from one."
        ),
        "letter_use_letter_route": (
            "Draft the letter to the bank from the request: POST"
            " /realisation-requests/{realisation_request_id}/letter."
        ),
        "send_in_progress": (
            "The letter for this request is already approved and on its way to the bank."
        ),
        "letter_drafted": "Drafted the letter to the bank for request {ref}",
        "letter_sent": "Letter to the bank for request {ref} was sent",
        "letter_subject_extension": "Request for extension of the realisation period",
        "letter_subject_write_off": "Request for write-off of unrealised export proceeds",
        "letter_subject_reduction": "Request for reduction in value of export proceeds",
    }
)
REALISATION_REQUEST_EVENTS.update(
    {
        "realisation_request.letter_drafted": "Letter to the bank drafted",
        "realisation_request.send_proposed": "Letter to the bank proposed for sending",
    }
)

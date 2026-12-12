"""#350 import lc presentations (ADR 0397 §9)

Moved from `app/core/copy.py` by #799; unchanged."""

from __future__ import annotations

from typing import Final

from app.core.copy.base import ACTION_LABELS, EVENT_LINES, SUBJECT_LABELS, TIMER_KIND_LABELS

LC_PRESENTATIONS_RECEIVED: Final[dict[str, str]] = {
    "not_found": "We couldn't find that presentation.",
    "lc_not_applicant_or_not_open": (
        "Presentations can only be recorded on an import LC the bank has issued and that is still "
        "open."
    ),
    "presentation_currency_mismatch": (
        "The presentation must be in the LC's currency ({currency})."
    ),
    "presentation_reference_taken": (
        "This LC already has a presentation with the bank reference {reference}."
    ),
    "presentation_locked": (
        "This presentation can't be edited any more: it is {status}. Only a newly received "
        "presentation can be changed."
    ),
    "presentation_not_decidable": (
        "This presentation is {status}, so it can't be accepted or refused now. If it is waiting "
        "for approval, reject that approval first."
    ),
    "reason_required": "Give a reason.",
    "presentation_not_payable": (
        "This presentation is {status}. Only accepted documents can be made payable."
    ),
    "due_date_required": "Give the date the payment is due.",
    "supplier_required": (
        "This LC has no supplier recorded, so there is no one to pay. Set the LC's beneficiary "
        "first."
    ),
    "presentation_not_cancellable": (
        "This presentation is {status}. Only a received or refused presentation can be cancelled."
    ),
    "presentation_changed": (
        "This presentation changed after it was sent for approval. Ask for the decision again."
    ),
    # Audit lines.
    "created": "Presentation {reference} received under LC {lc}",
    "updated": "Presentation {reference} changed",
    "accepted": "Documents of presentation {reference} accepted",
    "accept_proposed": "Waiving the discrepancies of presentation {reference} sent for approval",
    "approval_rejected": "Waiver of presentation {reference} not approved; back to received",
    "refused": "Documents of presentation {reference} refused: {reason}",
    "payable": "Presentation {reference} payable on {due_date} ({payment})",
    "paid": "Presentation {reference} paid ({payment})",
    "reverted": "Payment {payment} cancelled; presentation {reference} back to accepted",
    "cancelled": "Presentation {reference} cancelled: {reason}",
    # The approval.
    "approval_summary": "Accept discrepant documents {reference} under LC {lc}",
    "approval_reasoning": (
        "The bank reports {count} discrepancy(ies) in the supplier's documents for {currency} "
        "{amount}. Waiving them commits the company to pay under the LC."
    ),
    "approval_if_approved": "The documents are accepted and the amount counts as drawn on the LC.",
    # The deadline reminder.
    "decision_task": "Decide on presentation {reference} under LC {lc} (bank's deadline {date})",
    "decision_detail": (
        "Our bank asked whether we accept the supplier's documents. Accept or refuse before the "
        "bank's deadline."
    ),
    # The payment out the payable drafts.
    "payment_notes": "LC {lc} presentation {reference}",
    "payment_mismatch": (
        "Payment {payment} was recorded but doesn't match presentation {reference} (amount, "
        "currency or supplier changed): the presentation stays payable. Check the payment."
    ),
    "stale_rejection": (
        "An approval for presentation {reference} was rejected after the presentation moved on; "
        "nothing changed."
    ),
}
LC_PRESENTATION_STATUS_LABELS: Final[dict[str, str]] = {
    "received": "Received",
    "under_review": "Waiting for approval",
    "accepted": "Accepted",
    "refused": "Refused",
    "payable": "Payable",
    "paid": "Paid",
    "cancelled": "Cancelled",
}
ACTION_LABELS.update(
    {"accept_lc_discrepancies": "Accept discrepant LC documents (commits payment)"}
)
EVENT_LINES.update(
    {
        "lc_presentation_received.created": "LC presentation received",
        "lc_presentation_received.updated": "LC presentation changed",
        "lc_presentation_received.decided": "LC presentation decided",
        "lc_presentation_received.payable": "LC presentation made payable",
        "lc_presentation_received.paid": "LC presentation paid",
        "lc_presentation_received.reverted": "LC presentation payment cancelled",
        "lc_presentation_received.cancelled": "LC presentation cancelled",
        "lc_presentation_received.decision_due": "LC presentation decision due",
        "lc_presentation_received.payment_mismatch": "LC presentation payment doesn't match",
    }
)
SUBJECT_LABELS.update({"lc_presentation_received": "LC presentation"})
TIMER_KIND_LABELS.update(
    {"lc_presentation_received.decision_due": "a reminder before the bank's waiver deadline"}
)

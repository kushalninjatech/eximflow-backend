"""#80 documentation desk (ADR 0456 "Documentation desk (#80)")

Moved from `app/core/copy.py` by #799; unchanged."""

from __future__ import annotations

from typing import Final

# One line of the plan per rule code (Next steps on the shipment; the manual twin).
DESK_DOCUMENTATION_ITEMS: Final[dict[str, str]] = {
    "required_doc_missing": "{document}: not on file yet",
    "required_doc_overdue": "{document}: overdue",
    "bl_draft_awaited": "{document} draft not received yet",
    "bl_draft_to_check": "{document} draft v{version}: check it",
    "bl_correction_pending": "{document} draft v{version}: {finding}",
    "bl_final_awaited": "{document} draft approved: waiting for the issued copy",
    "consistency_finding_open": "Document check: {finding}",
    "lc_presentation_window": "Present the documents under LC {lc}",
    "coo_or_certificate_missing": "{document}: certificate not on file yet",
    "requirements_stale": "Required documents not worked out yet",
    "collections_handoff": "Invoice {invoice}: payment follow-up starts (BL issued)",
}
# What each candidate does ("does" for the selector, the next action on Next steps), the tasks
# it asks a person to do, and the messages it proposes (our own templates; values from records).
DESK_DOCUMENTATION: Final[dict[str, str]] = {
    "finding": "{field} differs from the {source}",
    "finding_plain": "{field} needs checking",
    "transport_document": "Bill of lading",
    "no_lc_number": "(no number)",
    "no_invoice_number": "(draft)",
    # Candidate labels.
    "ask_upload": "Ask a person to upload or generate the {document}",
    "ask_chase": "Ask a person to chase {party} for the {document}",
    "remind_party": "Send a reminder to {party} for the {document}",
    "wait_draft": "Wait for the {document} draft from {party}",
    "wait_final": "Wait for the issued {document} from {party}",
    "ask_check_draft": "Ask a person to check {document} draft v{version}",
    "request_amendment": "Send correction request to {party}",
    "ask_amendment": "Ask a person to request a corrected {document} draft",
    "ask_finding": "Ask a person to review the document check finding",
    "ask_present": "Ask a person to present the documents under LC {lc}",
    "send_bank_set": "Send the bank set to {bank}",
    "refresh_requirements": "Work out the required documents again",
    "handoff": "Hand invoice {invoice} to the Collections desk",
    # Task titles and details (a person's to-do on the shipment).
    "task_upload": "Upload or generate the {document} for {ref}",
    "task_chase": "Chase {party} for the {document} for {ref}",
    "task_check_draft": "Check {document} draft v{version} for {ref}",
    "task_amendment": "Ask {party} for a corrected {document} draft for {ref}",
    "task_finding": "Review the document check finding on {ref}: {finding}",
    "task_present": "Present the documents for {ref} under LC {lc} by {date}",
    "task_present_detail": "The bank must receive the documents by {date} (presentation period "
    "from the shipment date, capped by the LC's expiry).",
    "no_contact": "no contact with an email address",
    # Messages.
    "reminder_subject": "{ref}: {document}",
    "reminder_body": (
        "Hello,\n\nFor our shipment {ref} we are still waiting for the {document}{due}. "
        "Please send it as soon as you can.\n\nThank you."
    ),
    "reminder_due": " (needed by {date})",
    "amendment_subject": "{ref}: please correct the {document} draft",
    "amendment_body": (
        "Hello,\n\nWe checked {document} draft v{version} for our shipment {ref} against our "
        "records and it needs these corrections:\n{lines}\n\nPlease send a corrected draft."
        "\n\nThank you."
    ),
    "amendment_line": "- {field}: shows {found}, should be {expected} as per our {source}",
    "amendment_line_expected": "- {field}: should be {expected} as per our {source}",
    "amendment_line_plain": "- {field}: please check it against our {source}",
    "bank_set_subject": "{ref}: documents under LC {lc}",
    "bank_set_body": (
        "Hello,\n\nPlease find attached the documents for our shipment {ref} under letter of "
        "credit {lc}, for presentation by {date}.\n\nThank you."
    ),
    # Reasoning shown on the approval.
    "reminder_trigger": "The {document} for {ref} is overdue.",
    "reminder_reasoning": "{party} provides it and it hasn't reached the shipment yet.",
    "reminder_if_approved": "A reminder goes to {party}'s contact from master data.",
    "draft_trigger": "The {document} draft for {ref} hasn't arrived; the documents cut-off is "
    "close.",
    "draft_reasoning": "The draft must be checked before the cut-off.",
    "final_trigger": "The issued {document} for {ref} hasn't arrived.",
    "final_reasoning": "The draft was approved and the issued copy is due.",
    "amendment_trigger": "The document check found {count} open finding(s) on {document} draft "
    "v{version} for {ref}.",
    "amendment_reasoning": "The draft differs from our records; the forwarder corrects drafts.",
    "amendment_if_approved": "The correction request goes to {party}'s contact from master data.",
    "bank_set_trigger": "The {document} for {ref} is issued and the documents the LC asks for "
    "are final.",
    "bank_set_reasoning": "Documents under LC {lc} must reach the bank by {date}.",
    "bank_set_if_approved": "The documents go to {bank}'s contact from master data.",
}

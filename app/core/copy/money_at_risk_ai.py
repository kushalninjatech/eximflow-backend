"""#671 money at risk, AI layer (ADR 0701): the template drafts per next step (the manual twin of
the AI draft), the draft's summary and reasoning, its error messages, and the AI-run summaries of
the two tasks."""

from __future__ import annotations

from typing import Final

from app.core.copy.ai_runs_api import AI_RUN_TASK_SUMMARIES

AI_RUN_TASK_SUMMARIES.update(
    {
        "money_at_risk_rank": "Ranked the money at risk and explained each item",
        "money_at_risk_draft": "Drafted a follow-up for money at risk",
    }
)

# One template per suggested action code. Params: {ref}, {amount} ("INR 50000.00"), {date} (the
# due date or "no date set"), {party} (the recipient), {company} (the workspace's name).
MONEY_AT_RISK_DRAFTS: Final[dict[str, dict[str, str]]] = {
    "file_claim": {
        "subject": "Incentive claim for {ref}",
        "body": (
            "Dear {party},\n\nPlease help us file the incentive claim for {ref}; {amount} is not "
            "claimed yet (claim deadline: {date}). Let us know what you need from us.\n\n"
            "Kind regards,\n{company}"
        ),
    },
    "clear_blocker": {
        "subject": "What blocks the claim for {ref}",
        "body": (
            "Dear {party},\n\nThe incentive claim for {ref} ({amount}) cannot be filed yet "
            "(claim deadline: {date}). Could you tell us what is needed to clear it?\n\n"
            "Kind regards,\n{company}"
        ),
    },
    "follow_up_claim": {
        "subject": "Claim status for {ref}",
        "body": (
            "Dear {party},\n\nOur claim for {ref} is filed, but {amount} has not been credited "
            "yet. Could you let us know its status and when the credit is expected?\n\n"
            "Kind regards,\n{company}"
        ),
    },
    "use_or_transfer_scrip": {
        "subject": "Scrip {ref} expires on {date}",
        "body": (
            "Dear {party},\n\nScrip {ref} still holds {amount} and expires on {date}. Could you "
            "help us use it against duty or transfer it before then?\n\n"
            "Kind regards,\n{company}"
        ),
    },
    "request_extension": {
        "subject": "Extension request: export proceeds for {ref}",
        "body": (
            "Dear {party},\n\nThe export proceeds of {amount} for {ref} were due to be realised "
            "by {date}. We request an extension of the realisation period. Please let us know "
            "which documents you need.\n\nKind regards,\n{company}"
        ),
    },
    "chase_buyer": {
        "subject": "Payment for {ref}",
        "body": (
            "Dear {party},\n\nThis is a friendly reminder that {amount} for {ref} is due by "
            "{date}. Please let us know when the payment will be made.\n\n"
            "Kind regards,\n{company}"
        ),
    },
    "chase_bank_certificate": {
        "subject": "Realisation certificate for {ref}",
        "body": (
            "Dear {party},\n\n{amount} was realised against {ref}, but we have not received the "
            "realisation certificate yet. Could you issue it?\n\nKind regards,\n{company}"
        ),
    },
    "use_or_roll_over_cover": {
        "subject": "Forward contract {ref}",
        "body": (
            "Dear {party},\n\nForward contract {ref} still has {amount} unused and matures on "
            "{date}. Could we discuss using or rolling it over?\n\nKind regards,\n{company}"
        ),
    },
    "present_documents": {
        "subject": "Documents under LC {ref}",
        "body": (
            "Dear {party},\n\nThe documents under LC {ref} for {amount} must be presented by "
            "{date}. We will present them before then; please let us know if anything else is "
            "needed.\n\nKind regards,\n{company}"
        ),
    },
    # --- #672 kinds (refund held, bank charges above the agreed tariff)
    "follow_up_refund": {
        "subject": "Refund held for {ref}",
        "body": (
            "Dear {party},\n\nThe refund of {amount} for {ref} has not been paid yet (expected "
            "by {date}). Could you let us know what holds it and when it will be paid?\n\n"
            "Kind regards,\n{company}"
        ),
    },
    "dispute_bank_charges": {
        "subject": "Bank charges on {ref}",
        "body": (
            "Dear {party},\n\nThe charges deducted on {ref} are {amount} above our agreed tariff. "
            "Please review them and refund the difference (dispute by {date}).\n\n"
            "Kind regards,\n{company}"
        ),
    },
}

MONEY_AT_RISK_AI_TEXT: Final[dict[str, str]] = {
    "item_not_found": "This item is not in your money at risk.",
    "no_contact": "{name} has no {channel} contact. Add one, or pick another contact.",
    "party_unavailable": "This party is archived or is not in your workspace.",
    "summary": "Message to {name}: {subject}",
    "note": "Note: {note}",
    "reasoning": "Drafted from money at risk at a person's request ({action}).",
    "if_approved": "The message is sent to {name}.",
    "drafted": "Follow-up drafted for {ref}; it waits in Approvals",
    "no_company": "our team",
}


# Wrap this module's groups for localisation (#799).
from app.core.localization import localize_groups  # noqa: E402

localize_groups(globals())

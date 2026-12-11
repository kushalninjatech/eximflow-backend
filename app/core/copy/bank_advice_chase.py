"""#883 bank advice chase: the Collections desk asks the exporter's own bank for the inward
remittance document of a payment (ADR 0456 "Bank advice chase (#883)"), and the errors of the
bank party on a company bank account. The document's name comes from the pack
(`pack.remittance.name`); core copy never names a country's document."""

from __future__ import annotations

from typing import Final

from app.core.copy.collections_desk import DESK_COLLECTIONS, DESK_COLLECTIONS_ITEMS

# --- #883 bank advice chase
DESK_COLLECTIONS_ITEMS.update(
    {
        "bank_advice_missing": "{document} not received yet for {amount} paid on {date} against "
        "{invoice}",
    }
)
DESK_COLLECTIONS.update(
    {
        "no_account": "our account",
        "message_bank_advice": "Ask {bank} for the {document}",
        "ask_bank_advice": "Ask a person to get the document from the bank",
        "task_bank_advice": "Ask your bank for the {document} for {amount} received on {date} "
        "into {account} (invoice {invoice})",
        "bank_advice_subject": "{document} for {amount} received on {date}",
        "bank_advice_body": (
            "Dear {greeting},\n\nWe received {amount} on {date} into our account {account} for "
            "invoice {invoice}. Please send us the {document} for this payment so we can complete "
            "the export realisation.\n\nKind regards"
        ),
        "bank_advice_body_follow_up": (
            "Dear {greeting},\n\nThis is a reminder of our earlier request. We received {amount} "
            "on {date} into our account {account} for invoice {invoice}. Please send us the "
            "{document} for this payment so we can complete the export realisation.\n\n"
            "Kind regards"
        ),
        "bank_advice_trigger": "{amount} was received on {date} for invoice {invoice}; the "
        "{document} is not mapped yet.",
        "bank_advice_reasoning": "The bank issues the {document} for a payment it received; the "
        "export realisation waits for it.",
    }
)

# Errors setting the bank party of a company bank account (422, `details.code`).
BANK_ADVICE: Final[dict[str, str]] = {
    "bank_party_not_found": "That bank was not found. Pick a bank from your parties.",
    "bank_party_role": "That party is not a bank. Add the bank role to it first, or pick a bank.",
}
# --- end #883


# Wrap this module's groups for localisation (#799).
from app.core.localization import localize_groups  # noqa: E402

localize_groups(globals())

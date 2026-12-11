"""#672 refunds held and bank charges: the two money-at-risk kinds (labels, actions, sentences)
and the bank charge tariff errors and audit lines."""

from __future__ import annotations

from typing import Final

from app.core.copy.money_at_risk import (
    MONEY_AT_RISK_ACTION_LABELS,
    MONEY_AT_RISK_EXPLANATIONS,
    MONEY_AT_RISK_KIND_LABELS,
)

# --- #672 refunds held and bank charges
MONEY_AT_RISK_KIND_LABELS.update(
    {
        "refund_held": "Refunds held",
        "bank_overcharge": "Bank charges above tariff",
    }
)
MONEY_AT_RISK_ACTION_LABELS.update(
    {
        "follow_up_refund": "Follow up the refund",
        "dispute_bank_charges": "Ask the bank to refund the excess",
    }
)
# Params: refund_held {programme} {amount} {declaration_ref} {days} {reason};
# bank_overcharge {bank} {charged} {date} {agreed} {amount}.
MONEY_AT_RISK_EXPLANATIONS.update(
    {
        "refund_held": (
            "{programme} of {amount} on {declaration_ref} is still unpaid {days} days after the "
            "export.{reason} Check its status with the tax authority and record what you find."
        ),
        "bank_overcharge": (
            "{bank} kept {charged} on the receipt of {date}; your agreed tariff allows {agreed}. "
            "Ask the bank to refund {amount}."
        ),
    }
)

MONEY_AT_RISK_REFUND_TEXT: Final[dict[str, str]] = {
    "no_declaration_ref": "the export declaration",
    "receipt_ref": "Receipt {date}",
}

BANK_CHARGE_TARIFF: Final[dict[str, str]] = {
    "not_latest": (
        "A tariff for this account and currency already starts on or after that date. Add a "
        "later one, or archive it first."
    ),
    "account_archived": "This bank account is archived.",
    "already_archived": "This tariff is already archived.",
    "not_found": "Bank charge tariff not found.",
    "created": "Bank charge tariff added: {currency} from {date}",
    "archived": "Bank charge tariff archived: {currency} from {date}",
}


# Wrap this module's groups for localisation (#799).
from app.core.localization import localize_groups  # noqa: E402

localize_groups(globals())

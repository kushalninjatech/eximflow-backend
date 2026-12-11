"""#697 Draft with AI: the credit_note and price_list kinds (amounts from the source)."""

from __future__ import annotations

from app.core.copy.draft_with_ai import AI_DRAFT_FIELDS, AI_DRAFT_MISSING, AI_DRAFTS

AI_DRAFTS["kind_credit_note"] = "Credit or debit note"
AI_DRAFTS["kind_price_list"] = "Price list"
for _key, _label in {
    "note_kind": "Credit or debit",
    "amount": "Amount",
    "tax_amount": "Tax amount",
    "reason": "Reason",
    "note_date": "Note date",
    "list_name": "List name",
    "valid_from": "Valid from",
    "valid_to": "Valid to",
    "moq": "Minimum order quantity",
}.items():
    AI_DRAFT_FIELDS[_key] = _label
AI_DRAFT_MISSING["amount_not_in_quote"] = "The amount isn't written in the quoted text"
AI_DRAFT_MISSING["currency_mismatch"] = "The quoted amount is in another currency"


# Later modules import the wrapped groups (#799); this one adds keys to groups wrapped elsewhere.
from app.core.localization import localize_groups  # noqa: E402

localize_groups(globals())

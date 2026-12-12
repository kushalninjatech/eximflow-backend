"""#675 tally read-back (ADR 0733)

Moved from `app/core/copy.py` by #799; unchanged."""

from __future__ import annotations

from app.core.copy.base import TALLY

TALLY.update(
    {
        "ledger_renamed": "Tally ledger {old} was renamed {new}; vouchers now post to {new}",
        "ledger_matched": "Linked to the Tally ledger {name}",
        "stock_item_renamed": "Tally stock item {old} was renamed {new}",
        "stock_item_matched": "Linked to the Tally stock item {name}",
        "review_opened": "Tally name {name} needs a decision",
        "review_resolved": "Tally name {name} reviewed: {action}",
        "review_not_found": "Tally review not found.",
        "review_closed": "This review was already settled.",
        "party_already_linked": "That party already has a Tally ledger.",
        "product_already_linked": "That product already has a Tally stock item.",
        "tally_name_unknown": "That name isn't in the latest list read from Tally.",
        "resolve_target_required": "Say which record to link, or choose to ignore this name.",
        "product_not_found": "Choose a product from this workspace.",
        "ledger_already_linked": "That Tally ledger already belongs to another party.",
        "stock_item_already_linked": "That Tally stock item already belongs to another product.",
    }
)

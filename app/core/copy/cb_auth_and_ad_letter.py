"""#680 CB_AUTH and AD_LETTER (ADR 0710)

Moved from `app/core/copy.py` by #799; unchanged."""

from __future__ import annotations

from typing import Final

from app.core.copy.base import DOCUMENT_TYPES

COMPOSE_PACK_LETTERS: Final[dict[str, str]] = {
    "purpose_required": "Choose what the letter is for: {purposes}.",
    "purpose_unknown": "This letter can't be drafted for '{purpose}'. Choose one of: {purposes}.",
    "purpose_not_supported": "This document has no purpose to choose; leave it out.",
    "customs_broker_required": (
        "Add the shipment's customs broker first: the letter of authority is addressed to it."
    ),
    "shipping_bill_required": (
        "Record the shipment's shipping bill number first: the letter quotes it."
    ),
    "no_remittance_allocated": (
        "Map an inward remittance to this shipment first: the letter lists the remittances."
    ),
}
DOCUMENT_TYPES.update(
    {
        "CB_AUTH": "Letter of authority to the customs broker",
        "AD_LETTER": "Letter to the AD bank",
    }
)

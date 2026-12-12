"""#255 commissions: sales representatives and commission agreements (ADR 0411). Never the

Moved from `app/core/copy.py` by #799; unchanged."""

from __future__ import annotations

from typing import Final

from app.core.copy.base import EVENT_LINES, SUBJECT_LABELS

# word for an AI program: the party role reads "Sales representative".
COMMISSIONS: Final[dict[str, str]] = {
    "agent_not_found": "Choose the sales representative from your parties.",
    "party_role_mismatch": (
        "{name} isn't set up as a sales representative. Add that role to the party first."
    ),
    "rate_needed": "A commission on the {basis} needs a rate (a percentage), not an amount.",
    "amount_needed": (
        "A commission {basis} needs an amount and its currency, not a rate (a percentage)."
    ),
    "rate_range": "The commission rate must be more than 0% and at most 100%.",
    "amount_range": "The commission amount must be more than 0.",
    "currency_invalid": "Choose an ISO 4217 currency for the commission amount.",
    "amount_precision": "{currency} amounts can't have that many decimal places.",
    "agreement_dates": "The agreement can't end before it starts.",
    "scope_buyer_invalid": "Choose the buyers this agreement covers from your customers.",
    "scope_country_invalid": "{country} isn't an ISO 3166 country code.",
    "agreement_not_found": "We couldn't find that commission agreement.",
    "agreement_in_use": (
        "Open sales orders use this commission agreement ({refs}). Choose another agreement on "
        "them, or close them, before archiving it."
    ),
    "agreement_ambiguous": (
        "More than one active commission agreement with {name} covers this order. Choose the "
        "one that applies."
    ),
    "agreement_not_applicable": (
        "{agreement} doesn't cover this order: check its sales representative, buyers, "
        "countries, dates and status."
    ),
    "agreement_needs_party": "Choose the sales representative before the commission agreement.",
    "no_agreement": (
        "No active commission agreement with {name} covers this order's buyer, destination and "
        "date, so no commission is set. Add or pick an agreement later."
    ),
    "created": "Commission agreement {name} added for {representative}",
    "updated": "Commission agreement {name} changed",
    "archived": "Commission agreement {name} archived",
    "order_agent_set": "Sales representative on sales order {ref} set to {representative}",
    "order_agent_cleared": "Sales representative removed from sales order {ref}",
}
COMMISSION_BASIS_LABELS: Final[dict[str, str]] = {
    "fob_value": "FOB value",
    "invoice_value": "Invoice value",
    "fixed_per_unit": "per unit",
    "fixed_per_order": "per order",
}
COMMISSION_EARNED_ON_LABELS: Final[dict[str, str]] = {
    "invoice_finalised": "When the invoice is finalised",
    "payment_received": "When the buyer pays",
}
COMMISSION_STATUS_LABELS: Final[dict[str, str]] = {
    "active": "Active",
    "suspended": "Suspended",
    "ended": "Ended",
}
COMMISSION_EVENTS: Final[dict[str, str]] = {
    "commission_agreement.created": "Commission agreement added",
    "commission_agreement.updated": "Commission agreement changed",
    "commission_agreement.archived": "Commission agreement archived",
    "sales_order.agent_set": "Sales representative changed",
}
EVENT_LINES.update(COMMISSION_EVENTS)
SUBJECT_LABELS.update({"commission_agreement": "Commission agreement"})


# copy.py wrapped every group defined before #338's block for localisation there; each of those
# modules wraps its own groups, so later modules import the wrapped objects (#799).
from app.core.localization import localize_groups  # noqa: E402

localize_groups(globals())

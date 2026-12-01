"""Every display string the API returns lives here, so wording is reviewable in one place.

Product voice (see the prototype's wording rules): never "agent"; say "AI",
"Suggested by AI", or the automation's job name. Verb-first actions.
Keys are stable; values are English and will move to i18n catalogues.
"""

from __future__ import annotations

from typing import Final

AUTOMATION_NAMES: Final[dict[str, str]] = {
    "smart_inbox": "Smart inbox",
    "document_reading": "Document reading",
    "document_check": "Document check",
    "document_drafting": "Document drafting",
    "follow_ups": "Follow-ups",
    "freight_quotes": "Freight quotes",
    "live_tracking": "Live tracking",
    "collections": "Collections",
}

LABELS: Final[dict[str, str]] = {
    "suggested_by_ai": "Suggested by AI",
    "read_by_ai": "Read by AI",
    "ai_analysis": "AI analysis",
    "not_stated": "Not stated",
    "sent_for_you": "Sent for you",
}

HEALTH: Final[dict[str, str]] = {
    "ok": "All systems working",
    "degraded": "Some systems are not responding",
}

REFERENCE: Final[dict[str, str]] = {
    "port_not_found": "We couldn't find a port with that UN/LOCODE.",
    "bad_cursor": "This page link is no longer valid. Reload the list.",
}

# Quotation / order arithmetic (app/services/pricing.py). `{name}` placeholders are filled in.
PRICING: Final[dict[str, str]] = {
    "unknown_currency": "{currency} isn't a currency we can price in. Use an ISO 4217 code like USD.",
    "currency_mismatch": "Every line must be in {expected}; one is in {currency}. Convert it first.",
    "no_lines": "Add at least one line.",
    "quantity_not_positive": "Quantities must be more than zero.",
    "negative_amount": "Prices, costs and charges can't be negative.",
    "not_finite": "Enter a real number.",
    "percent_out_of_range": "Percentages must be between 0 and 100.",
    "too_precise": "{currency} amounts can't have that many decimal places.",
    "discount_both": "Give the discount as a percentage or an amount, not both.",
    "discount_exceeds_subtotal": "The discount is larger than the lines it applies to.",
    "freight_not_allowed": "{incoterm} prices don't include freight. Remove it or change the Incoterm.",
    "insurance_not_allowed": "{incoterm} prices don't include insurance. Remove it or change the Incoterm.",
    "freight_required": "{incoterm} prices must include freight. Enter the freight amount.",
    "insurance_both": "Give the insurance as an amount or as a rate, not both.",
    "insurance_rate_too_high": "That insurance rate is too high to price.",
    "cover_out_of_range": "Insurance cover must be between 100% and 200% of the CIF value.",
    "amount_too_large": "That amount is too large.",
    "incomplete": "Still missing: {missing}.",
}

# Commercial module: status labels for boards and messages for refused actions.
ORDER_STATUS_LABELS: Final[dict[str, str]] = {
    "new": "New",
    "analysing": "Analysing",
    "quoted": "Quoted",
    "won": "Won",
    "lost": "Lost",
    "cancelled": "Cancelled",
    "draft": "Draft",
    "sent": "Sent",
    "accepted": "Accepted",
    "rejected": "Rejected",
    "expired": "Expired",
    "superseded": "Superseded",
    "pi_issued": "PI issued",
    "confirmed": "Confirmed",
    "partially_shipped": "Partially shipped",
    "shipped": "Shipped",
    "closed": "Closed",
    "issued": "Issued",
    "acknowledged": "Acknowledged",
    "in_production": "In production",
    "ready": "Ready",
    "dispatched": "Dispatched",
}

ORDERS: Final[dict[str, str]] = {
    "no_customer": "No customer",
    "no_supplier": "No supplier",
    "requirement_not_found": "Requirement not found.",
    "quotation_not_found": "Quotation not found.",
    "sales_order_not_found": "Sales order not found.",
    "purchase_order_not_found": "Purchase order not found.",
    "customer_not_found": "Choose an existing customer.",
    "supplier_not_found": "Choose an existing supplier.",
    "product_not_found": "One of the products doesn't exist.",
    "not_a_customer": "{name} isn't set up as a customer.",
    "not_a_supplier": "{name} isn't set up as a supplier.",
    "bad_transition": "A {kind} can't move from {current} to {target}.",
    "reason_required": "Give a reason.",
    "not_editable": "This {kind} can't be changed once it is {status}.",
    "needs_customer": "Link the requirement to a customer before drafting a quotation.",
    "needs_lines": "Add at least one line first.",
    "pricing_incomplete": "Finish the pricing before sending. Still missing: {missing}.",
    "quotation_expired": "This quotation expired on {date}. Revise it before accepting.",
    "lines_need_products": "Match every line to a product before accepting.",
    "revise_from": "Only a sent, rejected or expired quotation can be revised.",
    "no_lines_for_purchase": "No lines are ready for purchase orders. Give each line a supplier and a cost.",
    "lines_need_costs": "Add a supplier cost to every line that has a supplier.",
    "advance_both": "Give the advance as a percentage or an amount, not both.",
    "advance_too_large": "The advance can't be more than the order total.",
    "pi_needs_lines": "Add priced lines before issuing a proforma invoice.",
    "pi_already_issued": "Proforma invoice {number} is already issued.",
    "delivery_window": "The delivery window must end on or after it starts.",
    "quantity_needs_unit": "Give the quantity and its unit together.",
    "currency_unknown": "{currency} isn't an ISO 4217 currency we can price in.",
    "quantity_missing": "Add the quantity and unit to line {lines} before drafting a quotation.",
    "use_action": "Use {action} to do that.",
    "purchase_needs_confirmed": "Confirm the sales order before ordering from suppliers.",
    "missing_price": "the price on line {n}",
    "missing_freight": "freight",
    "missing_insurance": "insurance",
    "expiry_needs_date": "Set how long the quotation is valid before sending it.",
    "validity_past": "The validity date has already passed. Choose a later date.",
}


def all_strings() -> list[str]:
    return [
        *AUTOMATION_NAMES.values(),
        *LABELS.values(),
        *HEALTH.values(),
        *REFERENCE.values(),
        *PRICING.values(),
        *ORDER_STATUS_LABELS.values(),
        *ORDERS.values(),
    ]

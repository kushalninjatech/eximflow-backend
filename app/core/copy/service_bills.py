"""#196 service bills (ADR 0370)

Moved from `app/core/copy.py` by #799; unchanged."""

from __future__ import annotations

from typing import Final

from app.core.copy.base import MATCH_STATUS_LABELS

VENDOR_BILL_KIND_LABELS: Final[dict[str, str]] = {
    "goods": "Goods bill",
    "service": "Service bill",
}
COST_CATEGORY_LABELS: Final[dict[str, str]] = {
    "freight": "Freight",
    "customs_broker": "Customs broker",
    "transport": "Inland transport",
    "inspection": "Inspection",
    "bank_charges": "Bank charges",
    "insurance": "Insurance premium",
    "port": "Port charges",
    "other": "Other",
}
MATCH_STATUS_LABELS.update({"not_applicable": "No match needed"})
BUYING_SERVICE: Final[dict[str, str]] = {
    "service_bill_fields": "A {kind} doesn't take these fields: {fields}.",
    "service_bill_edit": (
        "A service bill's lines are fixed once it is recorded; change its number, dates or notes, "
        "or its allocations."
    ),
    "service_bill_match": "A service bill has no purchase order to match.",
    "bill_line_fields": (
        "A bill's lines can't be changed with these fields: {fields}. A service bill's lines are "
        "fixed once it is recorded (change its allocations instead); a goods bill's lines are on "
        "purchase-order lines."
    ),
    "payee_role": (
        "Service bills come from suppliers and service providers; {party} is only on the buyer "
        "side."
    ),
    "currency_invalid": "Choose a valid ISO 4217 currency for the bill.",
    "amount_too_precise": "Line {n}: {currency} amounts have {digits} decimals at most.",
    "allocation_exceeds_line": (
        "Line {n}: the allocations add up to {allocated}, more than the line's {amount}."
    ),
    "allocation_zero": "Line {n}: an allocation rounds to zero in {currency}.",
    "allocation_duplicate": "Line {n}: charge each shipment or sales order once.",
    "shipment_not_found": "Choose a shipment from this workspace.",
    "sales_order_not_found": "Choose a sales order from this workspace.",
    "shipment_archived": "Shipment {ref} is archived; restore it before charging costs to it.",
    "sales_order_archived": (
        "Sales order {ref} is archived; restore it before charging costs to it."
    ),
    "line_not_found": "That line isn't on this bill.",
    "vendor_bill_locked": "This bill was cancelled or archived; its allocations can't change.",
    "bill_created": "Service bill {ref} recorded ({number})",
    "bill_updated": "Service bill {ref} updated",
    "allocations_changed": "Service bill {ref}, line {n}: allocations changed",
}


# copy.py wrapped every group defined before #338's block for localisation there; each of those
# modules wraps its own groups, so later modules import the wrapped objects (#799).
from app.core.localization import localize_groups  # noqa: E402

localize_groups(globals())

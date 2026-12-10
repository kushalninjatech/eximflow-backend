"""#674 component demand (ADR 0731)

Moved from `app/core/copy.py` by #799; unchanged."""

from __future__ import annotations

from typing import Final

from app.core.copy.base import EVENT_LINES

DEMAND: Final[dict[str, str]] = {
    "not_found": "We couldn't find that component demand.",
    "sales_order_not_found": "We couldn't find that sales order.",
    "demand_not_found": "We couldn't find some of the component demand on this order. Reload.",
    "demand_not_open": (
        "Sales order {ref} is no longer confirmed or partly shipped, so its demand can't be"
        " ordered."
    ),
    "share_exceeds_open": (
        "Line {line_no}: {quantity} {unit} is more than the {open} {unit} still open on {ref}."
    ),
    "share_product_mismatch": (
        "Line {line_no}: this demand is for another component than the line's product."
    ),
    "shares_exceed_line": "Line {line_no}: the shares add up to more than the line's quantity.",
    "demand_mixed_entities": (
        "This demand comes from sales orders of different legal entities."
        " Raise one purchase order per entity."
    ),
    "demand_repeated": "The same demand is listed more than once. Give each demand one share.",
    "line_unit_not_component_unit": (
        "Line {line_no}: order {sku} in {unit}, the unit it is kept in."
    ),
    "demand_not_flagged": "This demand doesn't need a review.",
    "audit_linked": "Purchase order {ref} serves {shares} component demand rows",
    "audit_reviewed": "Component demand for {sku} on sales order {ref} reviewed",
}
EVENT_LINES["purchase_order.demand_linked"] = "Purchase order linked to component demand"
EVENT_LINES["component_demand.reviewed"] = "Component demand reviewed"

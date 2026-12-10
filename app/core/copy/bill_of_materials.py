"""#644 bill of materials

Moved from `app/core/copy.py` by #799; unchanged."""

from __future__ import annotations

from typing import Final

from app.core.copy.base import EVENT_LINES

BOM: Final[dict[str, str]] = {
    "bom_not_found": "This product has no bill of materials.",
    "product_archived": "This product is archived. Restore it before changing its bill of materials.",
    "stale_no_active": (
        "This bill of materials was removed after you loaded it. Reload and try again."
    ),
    "concurrent_save": "Someone saved this bill of materials at the same time. Reload and try again.",
    "bom_self_component": "Line {line_no}: a product can't be a component of itself.",
    "bom_cycle": (
        "Line {line_no}: {sku} already uses this product in its own bill of materials,"
        " so it can't be a component here."
    ),
    "bom_duplicate_component": (
        "Line {line_no}: this component is already on another line. Combine the quantities."
    ),
    "bom_component_not_found": "Line {line_no}: the component product wasn't found.",
    "bom_component_archived": (
        "Line {line_no}: {sku} is archived. Restore it or choose another component."
    ),
    "bom_unit_incompatible": (
        "Line {line_no}: {unit} doesn't convert to {component_unit}, the unit {sku} is kept in."
        " Add a unit conversion on that product or use its unit."
    ),
    "audit_revised": "Bill of materials revision {revision} saved for {sku}",
    "audit_retired": "Bill of materials revision {revision} of {sku} retired",
}
EVENT_LINES["product.bom_revised"] = "Bill of materials updated"
EVENT_LINES["product.bom_retired"] = "Bill of materials removed"

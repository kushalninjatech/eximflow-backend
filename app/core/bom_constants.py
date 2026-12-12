"""Value sets of bills of materials (ADR 0730), mirrored by CHECK constraints (ADR 0006)."""

from __future__ import annotations

from enum import StrEnum

# Event types #674 (component demand) hooks on: keep them exactly.
BOM_REVISED_EVENT = "product.bom_revised"
BOM_RETIRED_EVENT = "product.bom_retired"
# Most lines one revision may hold.
MAX_BOM_LINES = 200


class BomStatus(StrEnum):
    """A revision's state: one `active` per product; replaced ones are `superseded`, a removed
    BOM's last revision is `retired`. Revisions are never edited in place."""

    ACTIVE = "active"
    SUPERSEDED = "superseded"
    RETIRED = "retired"


# --- #674 component demand
class DemandReviewReason(StrEnum):
    """Why a component demand row needs a person's review (ADR 0731 §9): its BOM was revised or
    retired, or its sales order changed, after the demand was computed."""

    BOM_REVISED = "bom_revised"
    BOM_RETIRED = "bom_retired"
    ORDER_CHANGED = "order_changed"


# Events the demand writes and listens to (ADR 0731).
DEMAND_LINKED_EVENT = "purchase_order.demand_linked"
DEMAND_REVIEWED_EVENT = "component_demand.reviewed"
# --- end #674

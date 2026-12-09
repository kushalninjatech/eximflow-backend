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

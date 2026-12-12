"""Split a shipment and merge shipments (BM-92, SHP-17, ADR 0351): requests and results.

Quantities and package counts are checked by the service, not here, so a bad one gets the
ticket's own error (`split_quantity_invalid`, 422) instead of a generic validation error.
"""

from __future__ import annotations

import uuid
from decimal import Decimal
from typing import Annotated

from pydantic import BaseModel, Field, StringConstraints, model_validator

from app.schemas.common import StrictModel
from app.schemas.money import Reason
from app.schemas.shipment import ShipmentLineRead, ShipmentRead

MAX_SPLIT_LINES = 200
MAX_MERGE_SOURCES = 10


class ShipmentSplitLine(StrictModel):
    """One cargo line to move: all of it (`quantity` = the line's quantity) or part of it.
    `packages_count` overrides the proportional package count of a part."""

    line_id: uuid.UUID
    quantity: Annotated[Decimal, Field(allow_inf_nan=False)]
    packages_count: int | None = None


class ShipmentSplitRequest(StrictModel):
    lines: Annotated[list[ShipmentSplitLine], Field(min_length=1, max_length=MAX_SPLIT_LINES)]
    reason: Reason | None = None


class ShipmentMergeRequest(StrictModel):
    """Fold `from_shipment_ids` into `into_shipment_id`. `into_version` is the target's version
    the person last saw (optimistic check, 412 when it moved)."""

    into_shipment_id: uuid.UUID
    from_shipment_ids: Annotated[list[uuid.UUID], Field(min_length=1, max_length=MAX_MERGE_SOURCES)]
    reason: Annotated[str, StringConstraints(strip_whitespace=True, min_length=3, max_length=500)]
    into_version: Annotated[int, Field(ge=1)]

    @model_validator(mode="after")
    def _distinct(self) -> ShipmentMergeRequest:
        if len(set(self.from_shipment_ids)) != len(self.from_shipment_ids):
            raise ValueError("List each shipment to merge once.")
        if self.into_shipment_id in self.from_shipment_ids:
            raise ValueError("A shipment can't be merged into itself.")
        return self


class ShipmentWithLines(ShipmentRead):
    """A shipment (`ShipmentRead`) with its cargo lines, as they stand after the split or merge."""

    lines: list[ShipmentLineRead]


class ShipmentSplitResult(BaseModel):
    source: ShipmentWithLines
    created: ShipmentWithLines


class MergedShipmentRef(BaseModel):
    id: uuid.UUID
    ref: str


class ShipmentMergeResult(BaseModel):
    shipment: ShipmentWithLines
    merged: list[MergedShipmentRef]

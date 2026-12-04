"""Duplicate a shipment (BM-92, SHP-22): the copy flags and the result with what was left out."""

from __future__ import annotations

import uuid
from datetime import date
from typing import Literal

from pydantic import BaseModel

from app.schemas.common import StrictModel
from app.schemas.shipment import ShipmentRead


class ShipmentDuplicateRequest(StrictModel):
    """What to copy into the new shipment. The sales order link is never copied."""

    copy_parties: bool = True
    copy_route: bool = True
    copy_lines: bool = False
    etd: date | None = None


class SkippedReference(BaseModel):
    """A party or product of the source that was left out of the copy."""

    kind: Literal["party", "product"]
    id: uuid.UUID
    reason: Literal["archived"] = "archived"


class ShipmentDuplicateResult(BaseModel):
    shipment: ShipmentRead
    skipped: list[SkippedReference]

"""Bill-of-materials request and response bodies (ADR 0730)."""

from __future__ import annotations

import uuid
from datetime import datetime
from decimal import Decimal
from typing import Annotated

from pydantic import BaseModel, ConfigDict, Field, PlainSerializer, StringConstraints

from app.core.bom_constants import MAX_BOM_LINES, BomStatus
from app.schemas.common import DecimalIn, StrictModel, UnitCode

_SIX = Decimal("0.000001")
_TWO = Decimal("0.01")


def _fixed6(value: Decimal) -> str:
    return format(value.quantize(_SIX), "f")


def _fixed2(value: Decimal) -> str:
    return format(value.quantize(_TWO), "f")


# Components can be tiny (0.0025 KGM per C62): six decimals, NUMERIC(18,6).
BomQuantity = Annotated[DecimalIn, Field(gt=0, max_digits=18, decimal_places=6)]
ScrapPct = Annotated[DecimalIn, Field(ge=0, lt=100, max_digits=5, decimal_places=2)]
BomNote = Annotated[str, StringConstraints(strip_whitespace=True, max_length=500)]
Decimal6 = Annotated[Decimal, PlainSerializer(_fixed6, return_type=str, when_used="json")]
Decimal2 = Annotated[Decimal, PlainSerializer(_fixed2, return_type=str, when_used="json")]


class BomLineIn(StrictModel):
    component_product_id: uuid.UUID
    quantity: BomQuantity = Field(
        description="Per one unit of the parent product's own unit, in `unit`."
    )
    unit: UnitCode = Field(description="UN/ECE Rec 20; must convert to the component's unit.")
    scrap_pct: ScrapPct = Decimal(0)
    note: BomNote | None = None


class BomWrite(StrictModel):
    """The whole BOM: saving it creates a new revision (line numbers follow the list order)."""

    note: BomNote | None = None
    lines: list[BomLineIn] = Field(min_length=1, max_length=MAX_BOM_LINES)


class BomLineRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    line_no: int
    component_product_id: uuid.UUID
    component_sku: str
    component_name: str
    component_unit: str
    component_archived: bool
    quantity: Decimal6
    unit: str
    scrap_pct: Decimal2
    note: str | None


class BomRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    product_id: uuid.UUID
    revision: int
    status: BomStatus
    note: str | None
    created_at: datetime
    created_by: uuid.UUID | None
    ended_at: datetime | None
    lines: list[BomLineRead]


class BomRevisionList(BaseModel):
    """Every revision, newest first."""

    items: list[BomRead]

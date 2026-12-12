"""Container load plan (SHP-03e, ADR 0356): computed on read from the packing list, never stored."""

from __future__ import annotations

import uuid
from decimal import Decimal
from enum import StrEnum
from typing import Literal

from pydantic import AwareDatetime, BaseModel, ConfigDict


class LoadWarningCode(StrEnum):
    OVER_PAYLOAD = "over_payload"
    NEAR_PAYLOAD = "near_payload"
    OVER_VOLUME = "over_volume"
    UNASSIGNED_PACKAGES = "unassigned_packages"
    MISSING_DIMENSIONS = "missing_dimensions"
    MISSING_WEIGHT = "missing_weight"
    DG_MIXED_CLASSES = "dg_mixed_classes"


class LoadWarning(BaseModel):
    code: LoadWarningCode
    container_id: uuid.UUID | None
    detail: str


class LoadLineRead(BaseModel):
    line_id: uuid.UUID
    line_no: int
    description: str
    packages: int
    gross_weight_kg: Decimal
    volume_cbm: Decimal | None
    imdg_class: str | None


class ContainerLoadRead(BaseModel):
    container_id: uuid.UUID
    container_number: str | None
    size_type: str | None
    # `typical`: the carrier-published figure for the size-type; null when none is known.
    capacity_source: Literal["container", "typical"] | None
    max_payload_kg: Decimal | None
    internal_volume_cbm: Decimal | None
    packages: int
    gross_weight_kg: Decimal
    volume_cbm: Decimal | None
    payload_utilisation_pct: Decimal | None
    volume_utilisation_pct: Decimal | None
    lines: list[LoadLineRead]
    warnings: list[LoadWarningCode]


class LoadPlanRead(BaseModel):
    model_config = ConfigDict(
        json_schema_extra={"description": "A shipment's container load plan."}
    )

    shipment_id: uuid.UUID
    packing_list_id: uuid.UUID | None
    containers: list[ContainerLoadRead]
    unassigned_packages: int
    warnings: list[LoadWarning]
    generated_at: AwareDatetime

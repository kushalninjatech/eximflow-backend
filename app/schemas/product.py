"""Product and dangerous-goods request/response schemas."""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Annotated, Any, Literal

from pydantic import BaseModel, ConfigDict, Field, StringConstraints, model_validator

from app.core.constants import ProductCategory
from app.schemas.common import CountryCode, Decimal4, DecimalIn, Name, StrictModel, UnitCode

Sku = Annotated[
    str, StringConstraints(strip_whitespace=True, min_length=1, max_length=64, pattern=r"^\S+$")
]
HsCode = Annotated[str, StringConstraints(strip_whitespace=True, pattern=r"^\d{4,12}$")]
Weight = Annotated[DecimalIn, Field(gt=0, max_digits=18, decimal_places=4)]


class _Weight(StrictModel):
    net_weight_per_unit: Weight | None = None
    weight_unit: UnitCode | None = None

    @model_validator(mode="after")
    def _weight_has_unit(self) -> _Weight:
        touched = {"net_weight_per_unit", "weight_unit"} & self.model_fields_set
        if touched and (self.net_weight_per_unit is None) != (self.weight_unit is None):
            raise ValueError("Set the net weight and its unit together.")
        return self


class ProductCreate(_Weight):
    sku: Sku
    name: Name
    description: Annotated[str, Field(max_length=5000)] | None = None
    category: ProductCategory = ProductCategory.OTHER
    hs_code: HsCode | None = None
    hs_country: CountryCode | None = None
    unit: UnitCode
    default_packing: Annotated[str, Field(max_length=200)] | None = None
    origin_country: CountryCode | None = None
    is_dg: bool = False
    attributes: dict[str, Any] = Field(default_factory=dict)


class ProductUpdate(_Weight):
    sku: Sku | None = None
    name: Name | None = None
    description: Annotated[str, Field(max_length=5000)] | None = None
    category: ProductCategory | None = None
    hs_code: HsCode | None = None
    hs_country: CountryCode | None = None
    unit: UnitCode | None = None
    default_packing: Annotated[str, Field(max_length=200)] | None = None
    origin_country: CountryCode | None = None
    is_dg: bool | None = None
    attributes: dict[str, Any] | None = None

    @model_validator(mode="after")
    def _required_stay_set(self) -> ProductUpdate:
        for name in ("sku", "name", "unit", "category", "is_dg"):
            if name in self.model_fields_set and getattr(self, name) is None:
                raise ValueError(f"{name} can't be empty.")
        return self


class ProductRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    sku: str
    name: str
    description: str | None
    category: ProductCategory
    hs_code: str | None
    hs_country: str | None
    unit: str
    default_packing: str | None
    net_weight_per_unit: Decimal4 | None
    weight_unit: str | None
    origin_country: str | None
    is_dg: bool
    attributes: dict[str, Any]
    version: int
    created_at: datetime
    updated_at: datetime
    archived_at: datetime | None = None


class DGInfoWrite(StrictModel):
    un_number: Annotated[str, StringConstraints(pattern=r"^\d{4}$")]
    proper_shipping_name: Name
    imdg_class: Annotated[str, StringConstraints(pattern=r"^[1-9](\.[1-6])?$")]
    subsidiary_risks: Annotated[
        list[Annotated[str, StringConstraints(pattern=r"^[1-9](\.[1-6])?$")]], Field(max_length=3)
    ] = Field(default_factory=list)
    packing_group: Literal["I", "II", "III"] | None = None
    marine_pollutant: bool = False
    flash_point_c: Annotated[DecimalIn, Field(ge=-273, le=1000, decimal_places=2)] | None = None
    ems: Annotated[str, Field(max_length=20)] | None = None


class DGInfoRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    product_id: uuid.UUID
    un_number: str
    proper_shipping_name: str
    imdg_class: str
    subsidiary_risks: list[str]
    packing_group: str | None
    marine_pollutant: bool
    flash_point_c: Decimal4 | None
    ems: str | None

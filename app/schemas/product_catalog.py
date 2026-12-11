"""Request/response schemas for a product's classifications, units, packings and price history
(ADR 0082)."""

from __future__ import annotations

import uuid
from datetime import date, datetime
from decimal import Decimal
from typing import Annotated

from pydantic import (
    BaseModel,
    BeforeValidator,
    ConfigDict,
    Field,
    PlainSerializer,
    StringConstraints,
    model_validator,
)

from app.core.pricing_constants import PriceHistoryKind
from app.packs.tariff import ExportPolicy, PolicyBasis
from app.schemas.common import Decimal4, DecimalIn, StrictModel, UnitCode
from app.schemas.reference import TariffLineRead


def _upper(value: object) -> object:
    return value.strip().upper() if isinstance(value, str) else value


def _plain(value: Decimal) -> str:
    """A factor without trailing zeros or exponent: 25, 0.001, 1000."""
    return format(value.normalize(), "f")


Factor = Annotated[DecimalIn, Field(gt=0, max_digits=24, decimal_places=12)]
FactorOut = Annotated[Decimal, PlainSerializer(_plain, return_type=str, when_used="json")]
Decimal6 = Annotated[
    Decimal, PlainSerializer(lambda v: format(v, "f"), return_type=str, when_used="json")
]
Quantity = Annotated[DecimalIn, Field(gt=0, max_digits=18, decimal_places=4)]
Weight = Annotated[DecimalIn, Field(ge=0, max_digits=18, decimal_places=4)]
PackageCode = Annotated[
    str, BeforeValidator(_upper), StringConstraints(pattern=r"^[A-Z0-9][A-Z0-9_-]{1,7}$")
]
ContainerCode = Annotated[
    str, BeforeValidator(_upper), StringConstraints(pattern=r"^[0-9A-Z]{2}[A-Z][0-9]$")
]
# Digits with the usual separators (8471.30.00, 8471 30 00); the pack checks the length.
TariffCodeIn = Annotated[
    str,
    StringConstraints(strip_whitespace=True, min_length=4, max_length=20, pattern=r"^[0-9 .\-]+$"),
]
Notes = Annotated[str, StringConstraints(strip_whitespace=True, max_length=2000)]


class IssueRead(BaseModel):
    code: str
    message: str


# ---------------------------------------------------------------- classifications


class ClassificationWrite(StrictModel):
    """The national tariff codes of the product in one country: the code it is exported under,
    the code it is imported under, or both (they differ where the schedules do, e.g. HTS and
    Schedule B). Each is validated by that country's pack."""

    export_code: TariffCodeIn | None = None
    import_code: TariffCodeIn | None = None
    notes: Notes | None = None

    @model_validator(mode="after")
    def _has_a_code(self) -> ClassificationWrite:
        if self.export_code is None and self.import_code is None:
            raise ValueError("Give the export code, the import code, or both.")
        return self


class TariffCodeRead(BaseModel):
    code: str
    formatted: str
    schedule: str
    hs6: str
    # Our reference line for the code, when the reference holds it.
    tariff_line: TariffLineRead | None = None


class ExportPolicyRead(BaseModel):
    policy: ExportPolicy | None
    label: str | None
    basis: PolicyBasis
    conditions: str
    matched_prefix: str | None
    valid_from: date | None
    valid_to: date | None
    # False: the pack doesn't hold every regulated entry; `note` asks the person to confirm.
    rules_complete: bool
    source: str
    note: str | None = None


class IncentiveRateRead(BaseModel):
    programme: str
    programme_name: str
    matched_prefix: str
    # Percent of the FOB value, after scheme-wide adjustments in force on `as_of`.
    rate_pct: Decimal4
    notified_rate_pct: Decimal4
    cap_amount: Decimal4 | None
    notified_cap_amount: Decimal4 | None
    cap_currency: str | None
    cap_unit: str | None
    valid_from: date
    valid_to: date | None
    # False while a figure comes from a secondary source awaiting confirmation.
    verified: bool
    # Automatic costing uses only verified rates (ADR 0126); others are shown, not priced in.
    used_in_costing: bool
    sources: list[str]
    notes: list[str]


class ClassificationRead(BaseModel):
    product_id: uuid.UUID
    country: str
    # The pack that validated the codes (EU member states share the EU pack).
    pack: str
    export_tariff: TariffCodeRead | None
    import_tariff: TariffCodeRead | None
    notes: str | None
    # Pack data for the export code on `as_of` (PRD-03b): policy and incentive rates.
    as_of: date
    export_policy: ExportPolicyRead | None
    incentive_rates: list[IncentiveRateRead]
    warnings: list[IssueRead]
    version: int
    updated_at: datetime


# ---------------------------------------------------------------- units


class UnitConversionWrite(StrictModel):
    unit: UnitCode
    # How many of the product's unit one `unit` is. Leave it out for units of the same kind with
    # a fixed factor (TNE for a KGM product): it is filled in.
    factor: Factor | None = None


class ProductUnitsWrite(StrictModel):
    conversions: Annotated[list[UnitConversionWrite], Field(max_length=50)]


class UnitConversionRead(BaseModel):
    unit: str
    name: str
    kind: str
    factor: FactorOut
    # Fixed by SI factors rather than typed.
    fixed: bool


class ProductUnitsRead(BaseModel):
    product_id: uuid.UUID
    base_unit: str
    base_unit_name: str | None
    conversions: list[UnitConversionRead]
    # The product's version: `PUT` takes it as `If-Match` (units are part of the product).
    version: int


# ---------------------------------------------------------------- packings


class ContainerFill(StrictModel):
    container_type: ContainerCode
    packages: Annotated[int, Field(gt=0, le=1_000_000)]


class _PackingFields(StrictModel):
    inner_package_type: PackageCode | None = None
    inner_count: Annotated[int, Field(gt=0, le=1_000_000)] | None = None
    net_weight: Weight | None = None
    tare_weight: Weight | None = None
    gross_weight: Weight | None = None
    weight_unit: UnitCode | None = None
    length: Quantity | None = None
    width: Quantity | None = None
    height: Quantity | None = None
    dimension_unit: UnitCode | None = None
    packages_per_pallet: Annotated[int, Field(gt=0, le=1_000_000)] | None = None
    container_fill: Annotated[list[ContainerFill], Field(max_length=30)] | None = None
    notes: Notes | None = None


class PackingCreate(_PackingFields):
    name: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=120)]
    # UN/ECE Rec 21 code (DR drum, BG bag, CT carton, PX pallet...).
    package_type: PackageCode
    quantity_per_package: Quantity
    # Defaults to the product's unit.
    quantity_unit: UnitCode | None = None
    is_default: bool = False


class PackingUpdate(_PackingFields):
    name: (
        Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=120)]
        | None
    ) = None
    package_type: PackageCode | None = None
    quantity_per_package: Quantity | None = None
    quantity_unit: UnitCode | None = None
    is_default: bool | None = None

    @model_validator(mode="after")
    def _required_stay_set(self) -> PackingUpdate:
        for name in ("name", "package_type", "quantity_per_package", "quantity_unit", "is_default"):
            if name in self.model_fields_set and getattr(self, name) is None:
                raise ValueError(f"{name} can't be empty.")
        return self


class ContainerFillRead(BaseModel):
    container_type: str
    packages: int


class PackingRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    product_id: uuid.UUID
    name: str
    package_type: str
    package_type_name: str | None = None
    quantity_per_package: Decimal4
    quantity_unit: str
    inner_package_type: str | None
    inner_count: int | None
    net_weight: Decimal4 | None
    tare_weight: Decimal4 | None
    gross_weight: Decimal4 | None
    weight_unit: str | None
    length: Decimal4 | None
    width: Decimal4 | None
    height: Decimal4 | None
    dimension_unit: str | None
    volume_cbm: Decimal6 | None
    packages_per_pallet: int | None
    container_fill: list[ContainerFillRead]
    is_default: bool
    notes: str | None
    version: int
    created_at: datetime
    updated_at: datetime
    archived_at: datetime | None = None


class PackingPlanRead(BaseModel):
    """How a quantity packs in one packing (the packing-list builder's seam, ADR 0082)."""

    product_id: uuid.UUID
    packing_id: uuid.UUID
    quantity: Decimal4
    unit: str
    packages: int
    full_packages: int
    last_package_quantity: Decimal4 | None
    net_weight: Decimal4 | None
    gross_weight: Decimal4 | None
    weight_unit: str | None
    volume_cbm: Decimal6 | None
    pallets: int | None
    containers: dict[str, int]


# ---------------------------------------------------------------- price history


class PriceHistoryEntry(BaseModel):
    kind: PriceHistoryKind
    document_id: uuid.UUID
    line_id: uuid.UUID
    ref: str
    revision: int | None
    status: str
    status_label: str
    buyer_id: uuid.UUID
    buyer_name: str
    # When the price was offered (quotation sent, else created) or agreed (order confirmed, else
    # created).
    priced_at: datetime
    currency: str
    incoterm: str | None
    incoterm_place: str | None
    quantity: Decimal4
    unit: str
    unit_price: Decimal4 | None
    discount_pct: Decimal4


class BuyerPriceSummary(BaseModel):
    buyer_id: uuid.UUID
    buyer_name: str
    currency: str
    unit: str
    count: int
    last_price: Decimal4 | None
    last_ref: str
    last_priced_at: datetime
    min_price: Decimal4 | None
    max_price: Decimal4 | None


class PriceHistoryPage(BaseModel):
    items: list[PriceHistoryEntry]
    next_cursor: str | None = None
    # Per buyer, currency and unit over the whole filter (not just this page).
    buyers: list[BuyerPriceSummary]

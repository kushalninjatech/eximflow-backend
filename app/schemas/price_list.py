"""Price list request/response schemas (PRL-01..04, QUO-02 lookup; ADR 0083)."""

from __future__ import annotations

import uuid
from datetime import date, datetime
from decimal import Decimal
from typing import Annotated

from pydantic import (
    AfterValidator,
    BaseModel,
    ConfigDict,
    Field,
    StringConstraints,
    model_validator,
)

from app.core.constants import ProductCategory
from app.core.order_constants import IncotermCode
from app.core.pricing_constants import (
    BulkUpdateMethod,
    CandidateOutcome,
    PriceListStatus,
    PriceScope,
    RoundingMode,
)
from app.schemas.common import CountryCode, CurrencyCode, Decimal4, DecimalIn, StrictModel, UnitCode
from app.validators.iso import validate_currency

Price = Annotated[DecimalIn, Field(ge=0, max_digits=18, decimal_places=4)]
Quantity = Annotated[DecimalIn, Field(gt=0, max_digits=18, decimal_places=4)]
ListName = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=200)]
Place = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=200)]
Notes = Annotated[str, StringConstraints(strip_whitespace=True, max_length=5000)]
LineNotes = Annotated[str, StringConstraints(strip_whitespace=True, max_length=500)]


def _tradable(code: str) -> str:
    result = validate_currency(code, tradable=True)
    if not result.ok or result.value is None:
        raise ValueError(result.message or "Use an ISO 4217 currency code like USD.")
    return result.value


TradableCurrency = Annotated[CurrencyCode, AfterValidator(_tradable)]


def _check_validity(valid_from: date | None, valid_to: date | None) -> None:
    if valid_from is not None and valid_to is not None and valid_from > valid_to:
        raise ValueError("The list can't end before it starts.")


class _Header(StrictModel):
    incoterm: IncotermCode | None = None
    incoterm_place: Place | None = None
    valid_from: date | None = None
    valid_to: date | None = None
    # Named buyers (parties) the list applies to.
    buyer_ids: Annotated[list[uuid.UUID], Field(max_length=500)] | None = None
    # Buyer countries the list applies to. No buyers and no countries: a general list.
    countries: Annotated[list[CountryCode], Field(max_length=250)] | None = None
    notes: Notes | None = None


class PriceListCreate(_Header):
    """A new list starts as a draft; add lines, then set `status: active`."""

    name: ListName
    currency: TradableCurrency

    @model_validator(mode="after")
    def _validity(self) -> PriceListCreate:
        _check_validity(self.valid_from, self.valid_to)
        return self


class PriceListUpdate(_Header):
    name: ListName | None = None
    # Only while the list has no lines (prices are in the old currency): clone it instead.
    currency: TradableCurrency | None = None
    status: PriceListStatus | None = None

    @model_validator(mode="after")
    def _required_stay_set(self) -> PriceListUpdate:
        for name in ("name", "currency", "status", "buyer_ids", "countries"):
            if name in self.model_fields_set and getattr(self, name) is None:
                raise ValueError(f"{name} can't be empty.")
        return self


class PriceBreakWrite(StrictModel):
    min_quantity: Quantity
    unit_price: Price


class PriceListLineWrite(StrictModel):
    product_id: uuid.UUID
    packing_id: uuid.UUID | None = None
    # The unit the price is per; defaults to the product's unit.
    unit: UnitCode | None = None
    moq: Quantity | None = None
    unit_price: Price
    breaks: Annotated[list[PriceBreakWrite], Field(max_length=20)] = Field(default_factory=list)
    notes: LineNotes | None = None

    @model_validator(mode="after")
    def _breaks(self) -> PriceListLineWrite:
        quantities = [b.min_quantity for b in self.breaks]
        if len(set(quantities)) != len(quantities):
            raise ValueError("Two quantity breaks start at the same quantity.")
        if self.moq is not None and any(q <= self.moq for q in quantities):
            raise ValueError("Quantity breaks must start above the minimum order quantity.")
        return self


class PriceListLinesWrite(StrictModel):
    """The whole grid: lines not sent are removed (PRL-02 saves the grid at once)."""

    lines: Annotated[list[PriceListLineWrite], Field(max_length=2000)]


class Rounding(StrictModel):
    # Round to a multiple of this (0.05, 1, 10). Without it prices keep 4 decimals.
    step: Annotated[DecimalIn, Field(gt=0, max_digits=18, decimal_places=4)] | None = None
    mode: RoundingMode = RoundingMode.HALF_UP


class BulkUpdate(StrictModel):
    """Change prices by a percentage (`5` = +5%) or an amount (`-0.25`), on every line or only
    the lines of some products or a category; `preview` shows the result without saving."""

    method: BulkUpdateMethod
    value: Annotated[DecimalIn, Field(max_digits=18, decimal_places=4)]
    rounding: Rounding = Field(default_factory=Rounding)
    product_ids: Annotated[list[uuid.UUID], Field(max_length=2000)] | None = None
    line_ids: Annotated[list[uuid.UUID], Field(max_length=2000)] | None = None
    category: ProductCategory | None = None
    include_breaks: bool = True
    preview: bool = False

    @model_validator(mode="after")
    def _sensible(self) -> BulkUpdate:
        if self.method is BulkUpdateMethod.PERCENT and self.value <= -100:
            raise ValueError("A percentage change must be above -100%.")
        if self.value == 0:
            raise ValueError("Give a change other than zero.")
        return self


class PriceListClone(StrictModel):
    """A new draft list from this one (PRL-04). A different currency needs `exchange_rate`:
    1 unit of this list's currency = `exchange_rate` units of the new one."""

    name: ListName
    currency: TradableCurrency | None = None
    exchange_rate: Annotated[DecimalIn, Field(gt=0, max_digits=24, decimal_places=10)] | None = None
    rounding: Rounding = Field(default_factory=Rounding)
    valid_from: date | None = None
    valid_to: date | None = None
    copy_buyers: bool = True

    @model_validator(mode="after")
    def _validity(self) -> PriceListClone:
        _check_validity(self.valid_from, self.valid_to)
        return self


# ---------------------------------------------------------------- reads


class BuyerRefRead(BaseModel):
    id: uuid.UUID
    name: str
    country: str | None = None


class PriceListRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    ref: str
    name: str
    status: PriceListStatus
    status_label: str
    currency: str
    incoterm: str | None
    incoterm_place: str | None
    valid_from: date | None
    valid_to: date | None
    buyers: list[BuyerRefRead]
    countries: list[str]
    notes: str | None
    cloned_from_id: uuid.UUID | None
    line_count: int
    version: int
    created_at: datetime
    updated_at: datetime
    archived_at: datetime | None = None


class PriceBreakRead(BaseModel):
    min_quantity: Decimal4
    unit_price: Decimal4


class PriceListLineRead(BaseModel):
    id: uuid.UUID
    product_id: uuid.UUID
    sku: str
    product_name: str
    product_archived: bool
    packing_id: uuid.UUID | None
    packing_name: str | None
    unit: str
    moq: Decimal4 | None
    unit_price: Decimal4
    breaks: list[PriceBreakRead]
    position: int
    notes: str | None


class PriceListDetail(PriceListRead):
    lines: list[PriceListLineRead]


class PriceChangeRead(BaseModel):
    line_id: uuid.UUID
    product_id: uuid.UUID
    sku: str
    # None: the line's base price; else the break starting at this quantity.
    break_min_quantity: Decimal4 | None
    old_price: Decimal4
    new_price: Decimal4


class BulkUpdateResult(BaseModel):
    applied: bool
    changes: list[PriceChangeRead]
    price_list: PriceListRead


# ---------------------------------------------------------------- lookup


class PriceMatchRead(BaseModel):
    price_list_id: uuid.UUID
    price_list_ref: str
    price_list_name: str
    scope: PriceScope
    currency: str
    incoterm: str | None
    incoterm_place: str | None
    valid_from: date | None
    valid_to: date | None
    line_id: uuid.UUID
    packing_id: uuid.UUID | None
    unit: str
    moq: Decimal4 | None
    # Per `unit`; the break that applied (None: the base price).
    unit_price: Decimal4
    break_min_quantity: Decimal4 | None
    quantity_in_line_unit: Decimal4 | None
    # When the asked unit differs from the line's: the price per asked unit.
    unit_price_per_asked_unit: Decimal4 | None
    # What a quotation line records as its price source.
    source_ref: str


class PriceCandidateRead(BaseModel):
    price_list_id: uuid.UUID
    price_list_ref: str
    price_list_name: str
    line_id: uuid.UUID
    scope: PriceScope | None
    outcome: CandidateOutcome
    outcome_label: str
    unit: str
    unit_price: Decimal4 | None


class PriceLookupRead(BaseModel):
    product_id: uuid.UUID
    buyer_id: uuid.UUID | None
    date: date
    quantity: Decimal4 | None
    unit: str
    currency: str | None
    incoterm: str | None
    packing_id: uuid.UUID | None
    found: bool
    match: PriceMatchRead | None
    explanation: str
    # Every list with a line for the product, the match first, then the outranked, then why
    # the others don't apply.
    candidates: list[PriceCandidateRead]


class PriceLookupQuery(BaseModel):
    """Parsed query of `GET /price-lists/lookup` (built by the endpoint)."""

    product_id: uuid.UUID
    buyer_id: uuid.UUID | None = None
    on: date | None = None
    quantity: Decimal | None = None
    unit: str | None = None
    packing_id: uuid.UUID | None = None
    currency: str | None = None
    incoterm: IncotermCode | None = None

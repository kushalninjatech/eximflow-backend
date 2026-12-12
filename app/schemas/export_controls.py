"""Export controls (ADR 0284): product classifications per regime, licences, drawdowns and
end-user statements. The contract wave-1 builds its API and checks on.

Amounts and quantities are exact: they arrive as strings or integers, never JSON floats, and leave
as strings with 4 decimals (`Decimal4`). Countries are ISO 3166-1 alpha-2 codes, currencies ISO
4217. Whether a regime exists in the workspace's packs, and whether a code has its shape, is the
service's check against the pack's `ExportControlRegime`.
"""

from __future__ import annotations

import uuid
from datetime import date, datetime
from typing import Annotated, Any

from pydantic import (
    AfterValidator,
    BaseModel,
    BeforeValidator,
    ConfigDict,
    Field,
    StringConstraints,
    model_validator,
)

from app.core.export_control_constants import ClassificationMethod, LicenceKind
from app.schemas.common import (
    CountryCode,
    CurrencyCode,
    Decimal4,
    DecimalIn,
    Name,
    StrictModel,
    UnitCode,
)
from app.schemas.money import Money, Notes, Reason, Ref120
from app.validators.iso import is_country, validate_currency


def _upper(value: object) -> object:
    return value.strip().upper() if isinstance(value, str) else value


# A cap is `Money` (positive, NUMERIC(18,4)); a quantity has the same shape.
Quantity = Annotated[DecimalIn, Field(gt=0, max_digits=18, decimal_places=4)]
# Codes are case-insensitive on input: upper-cased BEFORE the pattern check runs.
RegimeCode = Annotated[
    str, BeforeValidator(_upper), StringConstraints(pattern=r"^[A-Z][A-Z0-9_]*$", max_length=24)
]
ControlCode = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=32)]
LicenceNumber = Annotated[
    str, StringConstraints(strip_whitespace=True, min_length=1, max_length=64)
]
GeneralName = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=64)]


def _iso2(value: str) -> str:
    if not is_country(value):
        raise ValueError(f"{value} is not an ISO 3166-1 alpha-2 country code.")
    return value


def _iso4217(value: str) -> str:
    result = validate_currency(value)
    if not result.ok or result.value is None:
        raise ValueError(f"{value} is not an ISO 4217 currency code.")
    return result.value


# The shared shapes, plus membership of the ISO lists.
Country2 = Annotated[CountryCode, AfterValidator(_iso2)]
Currency = Annotated[CurrencyCode, AfterValidator(_iso4217)]


def _unique_countries(values: list[str]) -> list[str]:
    if len(set(values)) != len(values):
        raise ValueError("List each country once.")
    return values


Countries = Annotated[list[Country2], Field(max_length=250), AfterValidator(_unique_countries)]


# ---------------------------------------------------------------- classifications


class ClassificationCreate(StrictModel):
    """Classify a product under one regime: its code on the list, or not listed."""

    product_id: uuid.UUID
    regime: RegimeCode
    code: ControlCode | None = None
    not_listed: bool = False
    # Defaults to the regime's list version in force (the pack's `list_version`).
    list_version: Ref120 | None = None
    method: ClassificationMethod
    # Defaults to the person recording it.
    classified_by: uuid.UUID | None = None
    evidence_document_id: uuid.UUID | None = None
    review_on: date | None = None
    notes: Notes | None = None

    @model_validator(mode="after")
    def _code_or_not_listed(self) -> ClassificationCreate:
        if self.not_listed and self.code is not None:
            raise ValueError("A product that is not listed has no control code.")
        if not self.not_listed and self.code is None:
            raise ValueError("Give the control code, or mark the product as not listed.")
        return self


class ClassificationRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    product_id: uuid.UUID
    regime: str
    code: str | None
    not_listed: bool
    list_version: str
    method: ClassificationMethod
    classified_by: uuid.UUID
    evidence_document_id: uuid.UUID | None
    review_on: date | None
    notes: str | None
    archived_at: datetime | None
    version: int
    created_at: datetime
    updated_at: datetime


# ---------------------------------------------------------------- licences


class LicenceEndUser(StrictModel):
    """An end user the licence names: a party of the workspace, or a name and country."""

    name: Name
    country: Country2 | None = None
    party_id: uuid.UUID | None = None


class LicenceItem(StrictModel):
    """An item the licence covers: a control code, a product, or both."""

    code: ControlCode | None = None
    product_id: uuid.UUID | None = None

    @model_validator(mode="after")
    def _something(self) -> LicenceItem:
        if self.code is None and self.product_id is None:
            raise ValueError("An item names a control code or a product.")
        return self


def _caps_consistent(
    *,
    kind: LicenceKind | None,
    general_name: str | None,
    valid_from: date | None,
    valid_to: date | None,
    currency: str | None,
    value_cap: object,
    quantity_cap: object,
    quantity_unit: str | None,
) -> None:
    if kind is LicenceKind.GENERAL and general_name is None:
        raise ValueError("A general licence needs its name (such as the OGEL's).")
    if valid_from is not None and valid_to is not None and valid_to < valid_from:
        raise ValueError("A licence can't expire before it starts.")
    if value_cap is not None and currency is None:
        raise ValueError("A value cap needs its currency.")
    if quantity_cap is not None and quantity_unit is None:
        raise ValueError("A quantity cap needs its unit.")


class LicenceCreate(StrictModel):
    # Defaults to the workspace's default legal entity.
    entity_id: uuid.UUID | None = None
    regime: RegimeCode
    authority: Ref120
    number: LicenceNumber
    kind: LicenceKind
    general_name: GeneralName | None = None
    valid_from: date | None = None
    valid_to: date | None = None
    currency: Currency | None = None
    value_cap: Money | None = None
    quantity_cap: Quantity | None = None
    quantity_unit: UnitCode | None = None
    countries: Countries = Field(default_factory=list)
    end_users: list[LicenceEndUser] = Field(default_factory=list, max_length=200)
    items: list[LicenceItem] = Field(default_factory=list, max_length=500)
    document_id: uuid.UUID | None = None

    @model_validator(mode="after")
    def _consistent(self) -> LicenceCreate:
        _caps_consistent(
            kind=self.kind,
            general_name=self.general_name,
            valid_from=self.valid_from,
            valid_to=self.valid_to,
            currency=self.currency,
            value_cap=self.value_cap,
            quantity_cap=self.quantity_cap,
            quantity_unit=self.quantity_unit,
        )
        return self


class LicenceUpdate(StrictModel):
    """PATCH: only the fields sent change. The service checks the result as a whole (a value cap
    against the stored currency, validity against the stored dates). Regime and number identify
    the licence and don't change; what was drawn changes only through drawdowns."""

    authority: Ref120 | None = None
    kind: LicenceKind | None = None
    general_name: GeneralName | None = None
    valid_from: date | None = None
    valid_to: date | None = None
    currency: Currency | None = None
    value_cap: Money | None = None
    quantity_cap: Quantity | None = None
    quantity_unit: UnitCode | None = None
    countries: Countries | None = None
    end_users: Annotated[list[LicenceEndUser], Field(max_length=200)] | None = None
    items: Annotated[list[LicenceItem], Field(max_length=500)] | None = None
    document_id: uuid.UUID | None = None

    @model_validator(mode="after")
    def _consistent(self) -> LicenceUpdate:
        sent = self.model_fields_set
        if (
            {"valid_from", "valid_to"} <= sent
            and self.valid_from is not None
            and self.valid_to is not None
            and self.valid_to < self.valid_from
        ):
            raise ValueError("A licence can't expire before it starts.")
        if {"value_cap", "currency"} <= sent and self.value_cap is not None and not self.currency:
            raise ValueError("A value cap needs its currency.")
        if (
            {"quantity_cap", "quantity_unit"} <= sent
            and self.quantity_cap is not None
            and not self.quantity_unit
        ):
            raise ValueError("A quantity cap needs its unit.")
        if (
            {"kind", "general_name"} <= sent
            and self.kind is LicenceKind.GENERAL
            and not self.general_name
        ):
            raise ValueError("A general licence needs its name (such as the OGEL's).")
        return self


class DrawdownRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    licence_id: uuid.UUID
    shipment_id: uuid.UUID
    shipment_line_id: uuid.UUID | None
    # In the licence's quantity unit.
    quantity: Decimal4 | None
    value: Decimal4 | None
    currency: str | None
    created_at: datetime
    created_by: uuid.UUID | None
    # Set when the drawdown was reversed; it no longer counts against the licence.
    reversed_at: datetime | None
    # Who wrote it: "clearance" (the customs clearance hook) or "manual" (ADR 0455).
    source: str
    # Given back by hand (#510): who and why (null when the hook reversed it).
    reversed_by: uuid.UUID | None
    reversal_reason: str | None
    # Why it was recorded by hand (#510; null for the hook's rows).
    note: str | None


class LicenceRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    entity_id: uuid.UUID
    regime: str
    authority: str
    number: str
    kind: LicenceKind
    general_name: str | None
    valid_from: date | None
    valid_to: date | None
    currency: str | None
    value_cap: Decimal4 | None
    quantity_cap: Decimal4 | None
    quantity_unit: str | None
    value_used: Decimal4
    quantity_used: Decimal4
    countries: list[str]
    end_users: list[dict[str, Any]]
    items: list[dict[str, Any]]
    document_id: uuid.UUID | None
    archived_at: datetime | None
    version: int
    created_at: datetime
    updated_at: datetime


# ---------------------------------------------------------------- end-user statements


class EndUserStatementCreate(StrictModel):
    """A signed end-user statement, already stored as a document."""

    licence_id: uuid.UUID | None = None
    party_id: uuid.UUID
    document_id: uuid.UUID
    signed_on: date | None = None
    valid_to: date | None = None

    @model_validator(mode="after")
    def _dates(self) -> EndUserStatementCreate:
        if self.signed_on and self.valid_to and self.valid_to < self.signed_on:
            raise ValueError("A statement can't expire before it was signed.")
        return self


class EndUserStatementRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    licence_id: uuid.UUID | None
    party_id: uuid.UUID
    document_id: uuid.UUID
    signed_on: date | None
    valid_to: date | None
    archived_at: datetime | None
    created_at: datetime
    updated_at: datetime


# --- #510 drawdowns by hand (ADR 0455 §5)


class DrawdownReverse(BaseModel):
    """Give a drawdown back to the licence (approvers): why, in words."""

    model_config = ConfigDict(extra="forbid")

    reason: Reason


class DrawdownCreate(BaseModel):
    """Record by hand what a shipment (line) used of the licence: the value in the licence's
    currency and/or the quantity in its unit (the licence decides which it keeps)."""

    model_config = ConfigDict(extra="forbid")

    shipment_id: uuid.UUID
    shipment_line_id: uuid.UUID | None = None
    # In the licence's currency (no currency field).
    value: Money | None = None
    # In the licence's quantity unit.
    quantity: Quantity | None = None
    note: Reason

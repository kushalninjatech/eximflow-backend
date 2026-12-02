"""Credit limits, a customer's exposure and the credit hold of a sales order (PTY-03e, PTY-11,
SO-08; ADR 0132). Amounts are exact decimals with their ISO 4217 currency."""

from __future__ import annotations

import uuid
from datetime import date, datetime
from typing import Annotated

from pydantic import BaseModel, ConfigDict, Field, model_validator

from app.core import copy
from app.core.masters_constants import (
    CreditDecision,
    CreditHoldReason,
    CreditHoldStatus,
    CreditLimitSource,
    CreditLimitState,
    ExposureStatus,
)
from app.schemas.common import CurrencyCode, Decimal4, DecimalIn, ShortText, StrictModel

LimitAmount = Annotated[DecimalIn, Field(gt=0, max_digits=18, decimal_places=4)]
Conditions = Annotated[str, Field(max_length=2000)]


class CreditLimitCreate(StrictModel):
    source: CreditLimitSource = CreditLimitSource.INTERNAL
    insurer_name: ShortText | None = None
    policy_reference: Annotated[str, Field(min_length=1, max_length=100)] | None = None
    amount: LimitAmount
    currency: CurrencyCode
    valid_from: date | None = None
    valid_to: date | None = None
    conditions: Conditions | None = None

    @model_validator(mode="after")
    def _consistent(self) -> CreditLimitCreate:
        if self.valid_from and self.valid_to and self.valid_to < self.valid_from:
            raise ValueError(copy.CREDIT["dates"])
        if self.source is CreditLimitSource.CREDIT_INSURER and not self.insurer_name:
            raise ValueError(copy.CREDIT["insurer_required"])
        return self


class CreditLimitUpdate(StrictModel):
    insurer_name: ShortText | None = None
    policy_reference: Annotated[str, Field(min_length=1, max_length=100)] | None = None
    amount: LimitAmount | None = None
    currency: CurrencyCode | None = None
    valid_from: date | None = None
    valid_to: date | None = None
    conditions: Conditions | None = None

    @model_validator(mode="after")
    def _required_stay_set(self) -> CreditLimitUpdate:
        for name in ("amount", "currency"):
            if name in self.model_fields_set and getattr(self, name) is None:
                raise ValueError(f"{name} can't be empty.")
        if not self.model_fields_set:
            raise ValueError("Say what changes.")
        return self


class CreditLimitRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    party_id: uuid.UUID
    source: CreditLimitSource
    source_label: str = ""
    insurer_name: str | None
    policy_reference: str | None
    amount: Decimal4
    currency: str
    valid_from: date | None
    valid_to: date | None
    state: CreditLimitState = CreditLimitState.ACTIVE
    conditions: str | None
    archived_at: datetime | None
    version: int
    created_at: datetime
    updated_at: datetime


class ExposureAmount(BaseModel):
    """One component of the exposure in one currency, and in the base currency."""

    currency: str
    amount: Decimal4
    count: int
    base_amount: Decimal4 | None = None


class ExposureLimit(BaseModel):
    # None: the party's older single credit-limit field, counted as an internal limit.
    id: uuid.UUID | None
    source: CreditLimitSource
    amount: Decimal4
    currency: str
    valid_to: date | None
    base_amount: Decimal4 | None
    headroom: Decimal4 | None
    utilisation_pct: Decimal4 | None


class UnvaluedShipment(BaseModel):
    shipment_id: uuid.UUID
    ref: str


class ExposureRead(BaseModel):
    party_id: uuid.UUID
    base_currency: str
    as_of: date
    open_orders: list[ExposureAmount]
    shipped_not_invoiced: list[ExposureAmount]
    unpaid_invoices: list[ExposureAmount]
    total: Decimal4
    # Amounts that couldn't be converted (no rate within 30 days): left out of `total`.
    unconverted: list[ExposureAmount] = Field(default_factory=list)
    # Shipments that sailed without a value: listed, never guessed.
    unvalued_shipments: list[UnvaluedShipment] = Field(default_factory=list)
    limits: list[ExposureLimit]
    binding_limit_id: uuid.UUID | None = None
    headroom: Decimal4 | None = None
    status: ExposureStatus
    status_label: str = ""
    # The order being confirmed, when the exposure was computed for it.
    order_id: uuid.UUID | None = None
    order_amount: Decimal4 | None = None


class CreditHoldRead(BaseModel):
    """The credit approval a sales order waits for (or got). Amounts are in the workspace base
    currency, shown to finance and approvers only."""

    id: uuid.UUID
    status: CreditHoldStatus
    status_label: str = ""
    reason: CreditHoldReason
    currency: str
    order_amount: Decimal4 | None = None
    exposure_amount: Decimal4 | None = None
    limit_amount: Decimal4 | None = None
    over_by: Decimal4 | None = None
    limit_id: uuid.UUID | None = None
    amounts_visible: bool = False
    requested_by: uuid.UUID | None
    requested_at: datetime
    decided_by: uuid.UUID | None
    decided_at: datetime | None
    decision_note: str | None


class CreditApprovalRequest(StrictModel):
    decision: CreditDecision
    note: Annotated[str, Field(max_length=1000)] | None = None

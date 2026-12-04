"""Bank facilities and drawdowns (ADR 0391, BNK-05): field names match the frontend's
`BankFacility`, `FacilityDrawdown`, `BankFacilityCreate`, `DrawdownCreate` and `DrawdownRepay`
(with the core's jurisdiction-neutral kinds).

Amounts are strings with 4 decimals in the facility's currency (`Decimal4`). What the money
rules refuse (limit exceeded, another currency, bank not a bank) the service answers with the
codes the ticket lists.
"""

from __future__ import annotations

import uuid
from datetime import date, datetime
from typing import Annotated

from pydantic import BaseModel, Field, StringConstraints, field_validator, model_validator

# Re-exported for the endpoints (which never import models).
from app.core.money_constants import DrawdownStatus as DrawdownStatus
from app.core.money_constants import FacilityKind as FacilityKind
from app.schemas.common import CurrencyCode, Decimal4, DecimalIn, StrictModel
from app.schemas.money import Money, Notes, Ref120

FacilityName = Annotated[
    str, StringConstraints(strip_whitespace=True, min_length=1, max_length=120)
]
RatePct = Annotated[DecimalIn, Field(ge=0, le=100, max_digits=9, decimal_places=4)]
TenorDays = Annotated[int, Field(ge=1, le=3650)]


class BankFacilityCreate(StrictModel):
    # A party with the role `bank`.
    bank_id: uuid.UUID
    kind: FacilityKind
    # The bank's name for the line ("PCFC - USD").
    name: FacilityName
    currency: CurrencyCode
    limit_amount: Money
    # Days a drawdown may run before it is due; drawdowns default their due date from it.
    tenor_days: TenorDays | None = None
    # Annual rate, informational (interest isn't calculated).
    interest_rate_pct: RatePct | None = None
    sanctioned_on: date | None = None
    review_on: date | None = None
    notes: Notes | None = None


class BankFacilityUpdate(StrictModel):
    """PATCH: only the fields sent change; the kind never does. A null clears an optional field."""

    bank_id: uuid.UUID | None = None
    name: FacilityName | None = None
    currency: CurrencyCode | None = None
    limit_amount: Money | None = None
    tenor_days: TenorDays | None = None
    interest_rate_pct: RatePct | None = None
    sanctioned_on: date | None = None
    review_on: date | None = None
    notes: Notes | None = None

    @model_validator(mode="after")
    def _required_fields_stay_set(self) -> BankFacilityUpdate:
        for name in ("bank_id", "name", "currency", "limit_amount"):
            if name in self.model_fields_set and getattr(self, name) is None:
                raise ValueError(f"{name} can't be cleared.")
        return self


class DrawdownCreate(StrictModel):
    amount: Money
    drawn_on: date
    # Defaults to `drawn_on` + the facility's tenor (none without a tenor).
    due_on: date | None = None
    # The order, shipment or bill the money financed.
    reference: Ref120 | None = None
    shipment_id: uuid.UUID | None = None
    bank_submission_id: uuid.UUID | None = None
    # Only the facility's currency is accepted; sending another one is refused.
    currency: Annotated[str, StringConstraints(strip_whitespace=True, to_upper=True)] | None = None
    # Accept a drawdown above what is available (banks allow temporary excess); audited.
    allow_excess: bool = False

    @field_validator("currency")
    @classmethod
    def _not_blank(cls, value: str | None) -> str | None:
        return value or None


class DrawdownRepay(StrictModel):
    repaid_on: date


class FacilityDrawdownRead(BaseModel):
    id: uuid.UUID
    facility_id: uuid.UUID
    amount: Decimal4
    currency: str
    drawn_on: date
    due_on: date | None
    repaid_on: date | None
    reference: str | None
    shipment_id: uuid.UUID | None
    bank_submission_id: uuid.UUID | None
    status: DrawdownStatus
    # Days from today (in the workspace's zone) to the due date; negative when it has passed;
    # null once repaid or without a due date.
    days_to_due: int | None


class BankFacilityRead(BaseModel):
    id: uuid.UUID
    bank_id: uuid.UUID
    bank_name: str | None
    kind: FacilityKind
    # The workspace's country pack's name for the kind ("Packing credit" in India).
    kind_label: str
    name: str
    currency: str
    limit_amount: Decimal4
    tenor_days: int | None
    interest_rate_pct: Decimal4 | None
    sanctioned_on: date | None
    review_on: date | None
    notes: str | None
    # Outstanding and overdue drawdowns.
    drawn_amount: Decimal4
    # limit - drawn, never below zero (a temporary excess shows as 0 and utilised above 100).
    available_amount: Decimal4
    # drawn / limit as a percentage with 2 decimals ("24.00").
    utilised_pct: str
    drawdowns: list[FacilityDrawdownRead]
    archived_at: datetime | None
    version: int
    created_at: datetime
    updated_at: datetime

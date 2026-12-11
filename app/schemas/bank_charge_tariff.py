"""Bank charge tariffs (#672, SET-04)."""

from __future__ import annotations

import uuid
from datetime import date, datetime
from decimal import Decimal
from typing import Annotated, Self

from pydantic import BaseModel, ConfigDict, Field, StringConstraints, model_validator

from app.schemas.common import CurrencyCode, Decimal4, DecimalIn, StrictModel
from app.schemas.payments import MoneyOrZero

TariffNotes = Annotated[str, StringConstraints(strip_whitespace=True, max_length=500)]
Percent4 = Annotated[DecimalIn, Field(ge=0, le=100, max_digits=7, decimal_places=4)]
Percent2 = Annotated[DecimalIn, Field(ge=0, le=100, max_digits=5, decimal_places=2)]


class BankChargeTariffCreate(StrictModel):
    """What the bank may deduct from one inward remittance on the account: `flat_amount` plus
    `percent` of the remitted sum, kept within `min_amount`..`max_amount`, plus `tax_percent`."""

    currency: CurrencyCode
    flat_amount: MoneyOrZero = Decimal(0)
    percent: Percent4 | None = None
    min_amount: MoneyOrZero | None = None
    max_amount: MoneyOrZero | None = None
    tax_percent: Percent2 = Decimal(0)
    effective_from: date
    notes: TariffNotes | None = None

    @model_validator(mode="after")
    def _min_not_above_max(self) -> Self:
        if (
            self.min_amount is not None
            and self.max_amount is not None
            and self.min_amount > self.max_amount
        ):
            raise ValueError("min_amount must not be above max_amount")
        return self


class BankChargeTariffRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    bank_account_id: uuid.UUID
    currency: str
    flat_amount: Decimal4
    percent: Decimal4 | None
    min_amount: Decimal4 | None
    max_amount: Decimal4 | None
    tax_percent: Decimal4
    effective_from: date
    notes: str | None
    archived_at: datetime | None
    version: int
    created_at: datetime

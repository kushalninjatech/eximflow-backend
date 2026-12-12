"""Forward contracts (ADR 0373, FX-02): field names match the frontend's `ForwardContract`,
`ForwardCreate` and `ForwardCancel`.

Amounts are strings with 4 decimals in the base currency (`Decimal4`); rates have 6 (quote per 1
base); `gain_loss` is in the quote currency, positive for a gain. Currency codes and dates are
checked by the service, which answers 422 `fx_contract_currencies` / `fx_contract_dates`.
"""

from __future__ import annotations

import uuid
from datetime import date, datetime
from decimal import Decimal
from typing import Annotated

from pydantic import BaseModel, Field, PlainSerializer, StringConstraints, model_validator

from app.core.fx_constants import FxContractStatus
from app.schemas.common import Decimal4, DecimalIn, StrictModel

_RATE_SCALE = Decimal("0.000001")


def _rate6(value: Decimal) -> str:
    return format(value.quantize(_RATE_SCALE), "f")


Rate6 = Annotated[Decimal, PlainSerializer(_rate6, return_type=str, when_used="json")]
AmountIn = Annotated[DecimalIn, Field(gt=0, max_digits=18, decimal_places=4)]
RateIn = Annotated[DecimalIn, Field(gt=0, max_digits=18, decimal_places=6)]
# Upper-cased here; whether it is an ISO 4217 code is the service's 422 `fx_contract_currencies`.
CurrencyIn = Annotated[
    str, StringConstraints(strip_whitespace=True, to_upper=True, min_length=1, max_length=8)
]
BankName = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=200)]
BankRef = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=64)]
Reason = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=500)]
Notes = Annotated[str, StringConstraints(strip_whitespace=True, max_length=5000)]


class FxContractCreate(StrictModel):
    bank_name: BankName
    # The bank as a party (optional); must be a live party of this workspace.
    bank_party_id: uuid.UUID | None = None
    # The bank's deal number.
    bank_ref: BankRef | None = None
    # The frontend's `ref` on create is the bank's deal number: stored as `bank_ref`. Our own
    # reference (FWD/…) is always taken from the numbering series.
    ref: BankRef | None = None
    # Sold forward (the receivable's currency) and bought (usually the workspace base currency).
    base: CurrencyIn
    quote: CurrencyIn
    amount: AmountIn
    # Quote per 1 base.
    rate: RateIn
    # Defaults to today.
    booked_on: date | None = None
    maturity_date: date
    notes: Notes | None = None

    @model_validator(mode="after")
    def _one_bank_ref(self) -> FxContractCreate:
        if self.ref is not None and self.bank_ref is not None and self.ref != self.bank_ref:
            raise ValueError("Give the bank's deal number once, as bank_ref.")
        return self


class FxContractUpdate(StrictModel):
    """PATCH: only the fields sent change; anything else is a 422."""

    notes: Notes | None = None
    bank_ref: BankRef | None = None
    bank_party_id: uuid.UUID | None = None


class FxContractCancel(StrictModel):
    reason: Reason
    # Spot rate on the cancellation day (quote per 1 base), for the gain or loss on the balance.
    spot_rate: RateIn
    # Defaults to today.
    cancelled_on: date | None = None


class FxContractUtilise(StrictModel):
    """A receipt converted under the contract (#240)."""

    # In the contract's base currency.
    amount: AmountIn
    # Quote per 1 base on the day.
    spot_rate: RateIn
    # Defaults to today.
    utilised_on: date | None = None
    # The receipt the money came from: a receipt in the contract's base currency.
    payment_id: uuid.UUID | None = None
    reference: BankRef | None = None


class FxContractRollover(StrictModel):
    """Move the balance to a later maturity at a new rate (#240)."""

    to_maturity: date
    to_rate: RateIn
    # Defaults to today.
    rolled_on: date | None = None


class FxContractUtilisationRead(BaseModel):
    id: uuid.UUID
    payment_id: uuid.UUID | None
    reference: str | None
    amount: Decimal4
    utilised_on: date
    spot_rate: Rate6
    gain_loss: Decimal4


class FxContractRolloverRead(BaseModel):
    id: uuid.UUID
    from_maturity: date
    to_maturity: date
    from_rate: Rate6
    to_rate: Rate6
    rolled_on: date
    amount: Decimal4


class FxContractRead(BaseModel):
    id: uuid.UUID
    ref: str
    bank_name: str
    bank_party_id: uuid.UUID | None
    bank_ref: str | None
    base: str
    quote: str
    amount: Decimal4
    rate: Rate6
    booked_on: date
    maturity_date: date
    utilised_amount: Decimal4
    balance_amount: Decimal4
    status: FxContractStatus
    status_label: str
    utilisations: list[FxContractUtilisationRead]
    rollovers: list[FxContractRolloverRead]
    cancelled_on: date | None
    cancel_reason: str | None
    cancel_spot_rate: Rate6 | None
    gain_loss: Decimal4
    notes: str | None
    # Always true: only `finance:read` reads forward contracts.
    amounts_visible: bool = True
    archived_at: datetime | None
    version: int
    created_at: datetime

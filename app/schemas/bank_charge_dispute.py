"""The bank's answer to a bank-charge dispute on a receipt (#876, RCP-01)."""

from __future__ import annotations

import uuid
from datetime import date, datetime
from typing import Annotated, Self

from pydantic import BaseModel, ConfigDict, StringConstraints, model_validator

from app.core.copy.bank_charge_disputes import BANK_CHARGE_DISPUTE
from app.core.money_at_risk_constants import ChargeDisputeOutcome
from app.schemas.common import Decimal4, StrictModel
from app.schemas.money import Money

DisputeReference = Annotated[str, StringConstraints(strip_whitespace=True, max_length=120)]
DisputeNotes = Annotated[str, StringConstraints(strip_whitespace=True, max_length=500)]


class BankChargeDisputeCreate(StrictModel):
    """`refunded` with the amount the bank refunded (in the receipt's currency, at most its bank
    charges); `declined` with none. `answered_on` is the date of the refund credit or refusal."""

    outcome: ChargeDisputeOutcome
    refunded_amount: Money | None = None
    answered_on: date
    bank_reference: DisputeReference | None = None
    notes: DisputeNotes | None = None

    @model_validator(mode="after")
    def _amount_matches_outcome(self) -> Self:
        if self.outcome is ChargeDisputeOutcome.REFUNDED and self.refunded_amount is None:
            raise ValueError(BANK_CHARGE_DISPUTE["refund_needs_amount"])
        if self.outcome is ChargeDisputeOutcome.DECLINED and self.refunded_amount is not None:
            raise ValueError(BANK_CHARGE_DISPUTE["declined_has_amount"])
        return self


class BankChargeDisputeRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    payment_id: uuid.UUID
    outcome: ChargeDisputeOutcome
    currency: str
    refunded_amount: Decimal4 | None
    answered_on: date
    bank_reference: str | None
    notes: str | None
    archived_at: datetime | None
    version: int
    created_at: datetime

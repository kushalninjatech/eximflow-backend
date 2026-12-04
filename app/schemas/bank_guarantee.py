"""Bank guarantees and standby LCs (#284): request and response shapes.

Amounts are strings with 4 decimals in the guarantee's currency (`Decimal4`). What the business
rules refuse (a second linked record, a reduction that isn't lower, a claim period before the
issue date) the service answers with the codes the ticket lists.
"""

from __future__ import annotations

import uuid
from datetime import date, datetime
from typing import Annotated

from pydantic import BaseModel, Field, StringConstraints, model_validator

# Re-exported for the endpoints (which never import models).
from app.core.money_constants import ClaimResult as ClaimResult
from app.core.money_constants import GuaranteeDirection as GuaranteeDirection
from app.core.money_constants import GuaranteeEventKind as GuaranteeEventKind
from app.core.money_constants import GuaranteeInstrument as GuaranteeInstrument
from app.core.money_constants import GuaranteePurpose as GuaranteePurpose
from app.core.money_constants import GuaranteeRules as GuaranteeRules
from app.core.money_constants import GuaranteeStatus as GuaranteeStatus
from app.core.money_constants import GuaranteeTransition as GuaranteeTransition
from app.schemas.common import CurrencyCode, Decimal4, StrictModel
from app.schemas.money import Money, Notes, Reason

Reference = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=64)]


class LinkedRecord(BaseModel):
    """The one record the guarantee secures."""

    type: str
    id: uuid.UUID
    ref: str | None


class BankGuaranteeCreate(StrictModel):
    direction: GuaranteeDirection
    instrument: GuaranteeInstrument
    purpose: GuaranteePurpose
    rules: GuaranteeRules = GuaranteeRules.NONE
    amount: Money
    currency: CurrencyCode
    issue_date: date
    expiry_date: date
    # The last day a claim may be made; may be after the expiry date.
    claim_period_end: date | None = None
    applicant_id: uuid.UUID
    beneficiary_id: uuid.UUID
    # A party with the role bank.
    issuing_bank_id: uuid.UUID
    our_ref: Reference | None = None
    bank_ref: Reference | None = None
    # At most one of these four.
    sales_order_id: uuid.UUID | None = None
    purchase_order_id: uuid.UUID | None = None
    lc_id: uuid.UUID | None = None
    customs_declaration_id: uuid.UUID | None = None
    # Commission and charges, informational.
    notes: Notes | None = None


class BankGuaranteeUpdate(StrictModel):
    """PATCH (draft or active only): only the fields sent change; a null clears an optional one.
    Once active, the amount, currency and issue date are fixed (reduce or extend
    through events instead)."""

    instrument: GuaranteeInstrument | None = None
    purpose: GuaranteePurpose | None = None
    rules: GuaranteeRules | None = None
    amount: Money | None = None
    currency: CurrencyCode | None = None
    issue_date: date | None = None
    expiry_date: date | None = None
    claim_period_end: date | None = None
    applicant_id: uuid.UUID | None = None
    beneficiary_id: uuid.UUID | None = None
    issuing_bank_id: uuid.UUID | None = None
    our_ref: Reference | None = None
    bank_ref: Reference | None = None
    sales_order_id: uuid.UUID | None = None
    purchase_order_id: uuid.UUID | None = None
    lc_id: uuid.UUID | None = None
    customs_declaration_id: uuid.UUID | None = None
    notes: Notes | None = None

    @model_validator(mode="after")
    def _required_fields_stay_set(self) -> BankGuaranteeUpdate:
        for name in (
            "instrument",
            "purpose",
            "rules",
            "amount",
            "currency",
            "issue_date",
            "expiry_date",
            "applicant_id",
            "beneficiary_id",
            "issuing_bank_id",
        ):
            if name in self.model_fields_set and getattr(self, name) is None:
                raise ValueError(f"{name} can't be cleared.")
        return self


class GuaranteeEventCreate(StrictModel):
    """A reduction (`amount` is the new, lower amount), a claim (`amount` claimed and `result`),
    a release, or an extension (`on_date` is the new expiry date)."""

    kind: GuaranteeEventKind
    on_date: date
    amount: Money | None = None
    result: ClaimResult | None = None
    note: Notes | None = None


class GuaranteeTransitionBody(StrictModel):
    to: GuaranteeTransition
    reason: Reason | None = None


class GuaranteeEventRead(BaseModel):
    id: uuid.UUID
    guarantee_id: uuid.UUID
    kind: GuaranteeEventKind
    on_date: date
    amount: Decimal4 | None
    result: ClaimResult | None
    note: str | None
    created_at: datetime


class BankGuaranteeRead(BaseModel):
    id: uuid.UUID
    direction: GuaranteeDirection
    instrument: GuaranteeInstrument
    purpose: GuaranteePurpose
    rules: GuaranteeRules
    amount: Decimal4
    # The amount after reductions.
    current_amount: Decimal4
    currency: str
    issue_date: date
    expiry_date: date
    claim_period_end: date | None
    applicant_id: uuid.UUID
    applicant_name: str | None
    beneficiary_id: uuid.UUID
    beneficiary_name: str | None
    issuing_bank_id: uuid.UUID
    issuing_bank_name: str | None
    our_ref: str | None
    bank_ref: str | None
    sales_order_id: uuid.UUID | None
    purchase_order_id: uuid.UUID | None
    lc_id: uuid.UUID | None
    customs_declaration_id: uuid.UUID | None
    linked: LinkedRecord | None
    status: GuaranteeStatus
    status_reason: str | None
    notes: str | None
    # Days from today (in the workspace's zone) to the expiry date; negative once passed.
    days_to_expiry: int
    events: list[GuaranteeEventRead] = Field(default_factory=list)
    archived_at: datetime | None
    version: int
    created_at: datetime
    updated_at: datetime

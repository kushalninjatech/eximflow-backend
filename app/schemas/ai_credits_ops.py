"""Operator-side AI credits (`/ops/v1`, #711, ADR 0702): the top-up request queue, direct
credit changes, a workspace's account and ledger, and the rate card. Business records of a
workspace never appear here; the request reason is what the member typed to us."""

from __future__ import annotations

import uuid
from datetime import datetime
from decimal import Decimal
from typing import Literal, Self

from pydantic import BaseModel, ConfigDict, Field, model_validator

from app.core.ai_credits import MAX_CREDIT, CreditEntryKind, CreditRequestStatus, CreditState
from app.core.ai_usage import Meter
from app.schemas.common import StrictModel


class OpsWorkspaceRef(BaseModel):
    tenant_id: uuid.UUID
    name: str
    slug: str
    country: str


class OpsCreditRequestRead(BaseModel):
    id: uuid.UUID
    workspace: OpsWorkspaceRef
    reference: str
    status: CreditRequestStatus
    reason: str
    balance_at_request: Decimal
    balance_now: Decimal | None
    created_at: datetime
    requested_by_email: str | None
    resolved_at: datetime | None
    resolved_by_label: str | None
    resolution_note: str | None
    granted_amount: Decimal | None
    version: int


class OpsCreditRequestGrant(StrictModel):
    amount: Decimal = Field(gt=0, le=MAX_CREDIT, allow_inf_nan=False)
    note: str | None = Field(default=None, max_length=500)


class OpsCreditRequestDecline(StrictModel):
    note: str = Field(min_length=1, max_length=500)


class OpsCreditChange(StrictModel):
    """Add credits (`top_up`: more than 0) or correct the balance (`adjustment`: not 0, a
    deduction is negative). At most 4 decimal places."""

    kind: Literal["top_up", "adjustment"]
    amount: Decimal = Field(allow_inf_nan=False)
    reason: str = Field(min_length=1, max_length=500)

    @model_validator(mode="after")
    def _amount_in_range(self) -> Self:
        # A zero adjustment (and extra decimal places) is refused by the ledger with 400
        # `credit_amount_invalid`; a top-up of 0 or less is a malformed request.
        if self.kind == "top_up" and not 0 < self.amount <= MAX_CREDIT:
            raise ValueError(f"a top-up is more than 0 and at most {MAX_CREDIT:,}")
        if abs(self.amount) > MAX_CREDIT:
            raise ValueError(f"an adjustment is at most {MAX_CREDIT:,} either way")
        return self

    @property
    def entry_kind(self) -> CreditEntryKind:
        return CreditEntryKind(self.kind)


class OpsCreditEntryRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    created_at: datetime
    kind: CreditEntryKind
    amount: Decimal
    balance_after: Decimal
    unfunded: Decimal
    meter: Meter | None
    quantity: Decimal | None
    feature: str | None
    reason: str | None
    actor_label: str | None


class OpsCreditAccountRead(BaseModel):
    workspace: OpsWorkspaceRef
    state: CreditState
    balance: Decimal | None
    cycle_started_at: datetime | None
    cycle_credited: Decimal | None
    used_this_cycle: Decimal
    entries: list[OpsCreditEntryRead]


class OpsCreditRateRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    meter: Meter
    credits_per_unit: Decimal
    effective_from: datetime
    note: str | None


class OpsCreditRatesRead(BaseModel):
    current: list[OpsCreditRateRead]
    # Every row of the card, newest first (the current ones included).
    history: list[OpsCreditRateRead]

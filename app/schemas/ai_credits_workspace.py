"""AI credits for the workspace (ADR 0702, screen SET-16). Amounts are exact decimals (strings in
JSON). The internal cost of the AI work is never part of any of these."""

from __future__ import annotations

import uuid
from datetime import datetime
from decimal import Decimal
from typing import Annotated

from pydantic import BaseModel, ConfigDict, StringConstraints

from app.core.ai_credits import CreditEntryKind, CreditRequestStatus, CreditState
from app.core.ai_features import FeatureReason
from app.core.ai_usage import Meter, MeterUnit
from app.schemas.common import StrictModel


class CreditRequestSummary(BaseModel):
    id: uuid.UUID
    reference: str
    status: CreditRequestStatus
    created_at: datetime


class CreditStatusRead(BaseModel):
    state: CreditState
    # None when the workspace is not on credits.
    balance: Decimal | None
    cycle_started_at: datetime | None
    cycle_credited: Decimal | None
    open_request: CreditRequestSummary | None
    # True when running out of credits stops the AI. Always false until the credit policy
    # (#741) sets it; the banners for "low" and "paused" show only when it is true.
    pauses_at_zero: bool = False
    # Why AI is paused by a usage limit right now: credits_exhausted, credits_cap_reached or
    # allowance_exhausted. The same reason /ai/features reports. None when nothing is paused.
    paused_reason: FeatureReason | None = None


class CreditMeterUsage(BaseModel):
    meter: Meter
    name: str
    unit: MeterUnit
    unit_label: str
    quantity: Decimal
    # Credits used, funded or not: usage past zero is still usage.
    credits: Decimal


class CreditFeatureUsage(BaseModel):
    feature: str
    name: str
    credits: Decimal


class CreditRateRead(BaseModel):
    meter: Meter
    name: str
    unit: MeterUnit
    unit_label: str
    credits_per_unit: Decimal
    effective_from: datetime


class CreditsOverviewRead(CreditStatusRead):
    # Credits used since the cycle began: charged plus unfunded.
    used_this_cycle: Decimal
    # The part of that the balance could not cover.
    unfunded_this_cycle: Decimal
    by_meter: list[CreditMeterUsage]
    by_feature: list[CreditFeatureUsage]
    rates: list[CreditRateRead]


class CreditEntryRead(BaseModel):
    id: uuid.UUID
    created_at: datetime
    kind: CreditEntryKind
    kind_label: str
    amount: Decimal
    balance_after: Decimal
    unfunded: Decimal
    meter: Meter | None
    meter_name: str | None
    quantity: Decimal | None
    unit_label: str | None
    feature: str | None
    feature_name: str | None
    reason: str | None
    credit_request_reference: str | None


class CreditRequestCreate(StrictModel):
    reason: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=500)]


class CreditRequestRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    reference: str
    status: CreditRequestStatus
    reason: str
    balance_at_request: Decimal
    created_at: datetime
    resolved_at: datetime | None
    granted_amount: Decimal | None
    resolution_note: str | None

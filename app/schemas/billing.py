"""Billing reads (ADR 0435). Amounts and quantities are exact decimals, strings with 4 places in
JSON. No create/update schemas: only system code writes billing rows."""

from __future__ import annotations

import uuid
from datetime import date, datetime

from pydantic import BaseModel, ConfigDict

from app.core.billing_constants import (
    BillingEntitlementKey,
    BillingProviderKey,
    PlanInterval,
    SubscriptionStatus,
)
from app.schemas.common import CurrencyCode, Decimal4


class _Read(BaseModel):
    model_config = ConfigDict(from_attributes=True)


class PlanRead(_Read):
    code: str
    name: str
    description: str | None
    interval: PlanInterval
    trial_days: int
    is_public: bool
    sort_order: int
    archived_at: datetime | None


class PlanPriceRead(_Read):
    id: uuid.UUID
    plan_code: str
    currency: CurrencyCode
    amount: Decimal4
    extra_seat_amount: Decimal4
    effective_from: date


class EntitlementRead(_Read):
    plan_code: str
    key: BillingEntitlementKey
    # Seats and meter quantities per month; null = unlimited / no allowance.
    int_value: Decimal4 | None
    # Feature flags.
    bool_value: bool | None


class SubscriptionRead(_Read):
    """The workspace's subscription. The provider's own references stay internal."""

    id: uuid.UUID
    plan_code: str
    currency: CurrencyCode
    status: SubscriptionStatus
    trial_ends_at: datetime | None
    current_period_start: datetime | None
    current_period_end: datetime | None
    cancel_at_period_end: bool
    cancelled_at: datetime | None
    past_due_since: datetime | None
    extra_seats: int
    billing_email: str | None
    tax_registration_id: uuid.UUID | None
    provider: BillingProviderKey
    version: int
    created_at: datetime
    updated_at: datetime

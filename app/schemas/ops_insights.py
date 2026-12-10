"""Platform insights responses (#708, ADR 0703): aggregates per workspace, never customer content."""

from __future__ import annotations

import uuid
from datetime import date, datetime
from decimal import Decimal
from typing import Literal

from pydantic import BaseModel, ConfigDict

from app.core.ai_credits import CreditState
from app.core.ai_usage import Meter

FunnelKey = Literal[
    "created",
    "first_party",
    "first_shipment",
    "first_document_issued",
    "first_ai_use",
    "first_approval",
]
AlertKey = Literal["near_zero", "exhausted", "inactive_7d", "stalled_onboarding"]
SortKey = Literal["last_active", "created", "credits_used", "cost", "name"]
SortOrder = Literal["desc", "asc"]

_STRICT = ConfigDict(extra="forbid")


class FunnelStep(BaseModel):
    model_config = _STRICT

    key: FunnelKey
    at: datetime | None


class OpsInsightsRow(BaseModel):
    model_config = _STRICT

    workspace_id: uuid.UUID
    name: str
    slug: str
    country: str
    created_at: datetime
    plan_code: str | None
    members: int
    active_members_7d: int
    last_active_at: datetime | None
    # Steps of the adoption funnel reached, 1..6 ("created" counts).
    funnel_reached: int
    credit_state: CreditState
    credits_balance: Decimal | None
    credits_used_range: Decimal
    credits_unfunded_range: Decimal
    open_credit_requests: int
    # Sum of the daily increases of the month-to-date cost over the range (month resets handled).
    cost_usd_range: Decimal
    ai_events_range: int
    alerts: list[AlertKey]


class WeekCount(BaseModel):
    model_config = _STRICT

    # ISO week start (Monday).
    week: date
    count: int


class OpsInsightsTotals(BaseModel):
    model_config = _STRICT

    workspaces: int
    active_7d: int
    signups_by_week: list[WeekCount]
    credits_used_range: Decimal
    cost_usd_range: Decimal


class OpsInsightsList(BaseModel):
    model_config = _STRICT

    as_of: datetime | None
    range_from: date
    range_to: date
    totals: OpsInsightsTotals
    items: list[OpsInsightsRow]


class DayPoint(BaseModel):
    model_config = _STRICT

    day: date
    active_members: int
    ai_events: int
    credits_used: Decimal
    events_by_family: dict[str, int]


class MeterLine(BaseModel):
    model_config = _STRICT

    meter: Meter
    quantity: Decimal
    credits: Decimal
    cost_usd: Decimal


class OpsInsightsDetail(BaseModel):
    model_config = _STRICT

    workspace: OpsInsightsRow
    funnel: list[FunnelStep]
    days: list[DayPoint]
    meters_mtd: list[MeterLine]
    cost_usd_mtd: Decimal


class OpsInsightsRefreshed(BaseModel):
    model_config = _STRICT

    enqueued: int

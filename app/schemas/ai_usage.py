"""AI usage and allowances (ADR 0214, screen AI-14). Quantities are exact decimals (strings in
JSON); no money: prices are the owner's decision, and the internal model cost is never shown."""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from datetime import date, datetime
from decimal import Decimal

from pydantic import BaseModel, Field

from app.core.ai_usage import ZERO, AllowanceBehaviour, AllowanceStatus, Meter, MeterUnit
from app.schemas.common import StrictModel


class AIUsageMeterRead(BaseModel):
    meter: Meter
    name: str
    description: str
    unit: MeterUnit
    unit_label: str
    # This period's usage, and what the plan includes (null: no allowance on this meter).
    used: Decimal
    included: Decimal | None
    remaining: Decimal | None
    # Usage beyond the allowance (billed when the workspace chose `continue`).
    overage: Decimal
    percent_used: int | None
    status: AllowanceStatus
    status_label: str
    behaviour: AllowanceBehaviour
    behaviour_label: str
    # The meter's AI features are paused right now (current period, `pause`, used up).
    paused: bool
    # Feature keys a used-up `pause` allowance on this meter stops (ADR 0080 keys).
    pauses: list[str]
    events: int
    # EximFlow set this cap (an operator override or the platform default): the workspace cannot
    # change what happens at the cap (`PUT /ai/usage/allowances/{meter}` answers 409).
    locked: bool = False


class AIUsageRead(BaseModel):
    """`GET /ai/usage`: one period (a calendar month in the workspace's time zone)."""

    period: str = Field(examples=["2027-01"])
    period_start: datetime
    period_end: datetime
    time_zone: str
    current: bool
    meters: list[AIUsageMeterRead]
    # Feature keys paused by an allowance right now (also shown in `GET /ai/features`).
    paused_features: list[str]


class AIUsageAllowanceUpdate(StrictModel):
    """`PUT /ai/usage/allowances/{meter}`: what happens at 100% of the allowance."""

    behaviour: AllowanceBehaviour


@dataclass(frozen=True, slots=True)
class UsageRecorded:
    """What `UsageMeter.record` did. `duplicate` means the idempotency key was seen before and
    nothing was added (a redelivered task): `period`, `quantity` and `overage` are then the
    earlier event's, and `used` / `included` are not read (zero / None)."""

    meter: Meter
    idempotency_key: str
    duplicate: bool
    period: date
    quantity: Decimal
    overage: Decimal
    # The period's usage after this record, and the allowance it is measured against.
    used: Decimal
    included: Decimal | None
    event_id: uuid.UUID | None = None
    # A notice went out with this record (80% / 100%), once per period.
    warned: bool = False
    # Shadow work is never billable (ADR 0210 §9, ADR 0212): nothing was recorded.
    shadow: bool = False
    exhausted: bool = False
    # AI credits charged for this record (ADR 0702): 0 when duplicate, shadow, not on credits or
    # a free feature.
    credits: Decimal = ZERO


@dataclass(frozen=True, slots=True)
class UsageExport:
    filename: str
    media_type: str
    data: bytes
    rows: int


@dataclass(frozen=True, slots=True)
class RollupReport:
    rows: int = 0
    # Monthly rows whose running totals differed from their events (repaired).
    drifted: int = 0

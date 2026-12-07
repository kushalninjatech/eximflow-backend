"""Workspace AI limits (ADR 0210 §5.2-5.3, ADR 0213): request and response bodies."""

from __future__ import annotations

import uuid
from datetime import datetime
from decimal import Decimal
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

from app.core.autonomy_gates import MAX_WORKSPACE_DAILY_CAP, MIN_WORKSPACE_DAILY_CAP
from app.schemas.common import Decimal4, DecimalIn, StrictModel

DigestSchedule = Literal["off", "daily", "twice_daily", "weekly"]


class AIWorkspaceSettingsUpdate(StrictModel):
    """All four limits are sent together; the save replaces what was there."""

    daily_auto_cap: int = Field(ge=MIN_WORKSPACE_DAILY_CAP, le=MAX_WORKSPACE_DAILY_CAP)
    anomaly_hold: bool
    digest: DigestSchedule
    desk_case_budget_usd: DecimalIn = Field(
        ge=Decimal("0.50"), le=Decimal("100.00"), decimal_places=2
    )


class AIWorkspaceSettingsRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    daily_auto_cap: int
    anomaly_hold: bool
    digest: DigestSchedule
    desk_case_budget_usd: Decimal4
    version: int
    updated_at: datetime
    updated_by: uuid.UUID | None

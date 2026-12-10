"""Operator workspace list and detail (`/ops/v1/workspaces`, #715). Members are shown to
operators (names, emails, roles, last active); nothing else from inside the workspace."""

from __future__ import annotations

import uuid
from datetime import datetime
from decimal import Decimal
from typing import Annotated

from pydantic import BaseModel, Field, StringConstraints

from app.core.ai_credits import CreditState
from app.core.ai_usage import Meter
from app.core.constants import Role
from app.core.platform_ops_constants import HOLD_REASON_MAX, NOTE_MAX, PlatformHold
from app.schemas.common import StrictModel
from app.schemas.ops_ai_override import OpsAIOverrideRead


class OpsWorkspaceRow(BaseModel):
    tenant_id: uuid.UUID
    name: str
    slug: str
    country: str
    base_currency: str
    created_at: datetime
    status: str
    hold: PlatformHold | None
    hold_since: datetime | None
    plan_code: str | None
    members: int
    credit_state: CreditState
    credits_balance: Decimal | None


class OpsMemberRead(BaseModel):
    user_id: uuid.UUID
    full_name: str
    email: str
    role: Role
    status: str
    joined_at: datetime
    last_active_at: datetime | None


class OpsUsageLine(BaseModel):
    meter: Meter
    quantity: Decimal
    credits: Decimal


class OpsWorkspaceDetail(OpsWorkspaceRow):
    hold_reason: str | None = Field(description="Internal: operators only, never shown to members.")
    timezone: str
    trade_roles: list[str]
    members_list: list[OpsMemberRead]
    credits_cycle_started_at: datetime | None
    credits_cycle_credited: Decimal | None
    credits_used_cycle: Decimal
    open_credit_request_reference: str | None
    usage_period: str
    usage: list[OpsUsageLine]
    cost_usd_mtd: Decimal
    # The platform AI override (#716, ADR 0706); mode `none` when there is none.
    ai_override: OpsAIOverrideRead


class OpsWorkspaceSuspend(StrictModel):
    """The reason is trimmed; a blank one is refused."""

    reason: Annotated[
        str, StringConstraints(strip_whitespace=True, min_length=1, max_length=HOLD_REASON_MAX)
    ]


class OpsWorkspaceResume(StrictModel):
    note: str | None = Field(default=None, max_length=NOTE_MAX)

"""Platform operators (`/ops/v1`, #168, ADR 0269). Built by `PlatformOpsService`, never from ORM
rows directly."""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any

from pydantic import BaseModel, ConfigDict, Field

from app.core.platform_ops_constants import OperatorRole


class Operator(BaseModel):
    """The platform operator behind an `/ops/v1` request (staff organisation, active allow-list
    row, recent second factor)."""

    model_config = ConfigDict(frozen=True)

    user_id: uuid.UUID
    email: str
    full_name: str
    role: OperatorRole
    added_at: datetime
    step_up_age_minutes: int
    request_id: str | None = None


class OpsOperatorRead(BaseModel):
    """The signed-in platform operator."""

    user_id: uuid.UUID
    email: str = Field(examples=["ops@example.test"])
    full_name: str = Field(examples=["Synthetic Operator"])
    role: OperatorRole
    added_at: datetime
    step_up_age_minutes: int = Field(
        ge=0, description="Minutes since the second factor was verified in this session."
    )


class OperatorGrantRead(BaseModel):
    """One `platform_operators` row with its person (CLI output)."""

    user_id: uuid.UUID
    email: str
    full_name: str
    role: OperatorRole
    added_at: datetime
    revoked_at: datetime | None = None
    note: str | None = None


class OpsAuditRead(BaseModel):
    id: uuid.UUID
    at: datetime
    actor_user_id: uuid.UUID | None
    actor_label: str
    action: str
    target_type: str
    target_id: str
    details: dict[str, Any]
    request_id: str | None

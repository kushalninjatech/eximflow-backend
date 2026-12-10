"""Sign-up approval for operators (`/ops/v1`, #713, ADR 0705)."""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

from app.core.platform_ops_constants import SIGNUP_NOTE_MAX


class SignupApprovalSettingRead(BaseModel):
    required: bool = Field(description="New self-service sign-ups wait for an operator's approval.")
    updated_at: datetime | None = Field(default=None, description="Null until first changed.")
    updated_by_email: str | None = None


class SignupApprovalSettingWrite(BaseModel):
    model_config = ConfigDict(extra="forbid")

    required: bool


class SignupApprove(BaseModel):
    model_config = ConfigDict(extra="forbid")

    note: str | None = Field(default=None, max_length=SIGNUP_NOTE_MAX)


class SignupDecline(BaseModel):
    model_config = ConfigDict(extra="forbid")

    reason: str = Field(min_length=1, max_length=SIGNUP_NOTE_MAX)


class OpsSignupRead(BaseModel):
    tenant_id: uuid.UUID
    name: str
    country: str
    base_currency: str
    trade_roles: list[str]
    created_at: datetime
    creator_email: str | None = Field(examples=["founder@quicktrade.example"])
    status: Literal["pending", "active", "declined"]
    decided_at: datetime | None = None
    decision_note: str | None = None
    deletion_scheduled_for: datetime | None = Field(
        default=None, description="Declined sign-ups only: when the workspace is deleted."
    )

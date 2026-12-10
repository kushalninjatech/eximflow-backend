"""Usage limits in `/ops/v1` (#717, ADR 0763): the platform defaults and one workspace's
overrides, for the nine AI meters (monthly) and seats. Numbers, keys and workspace ids only."""

from __future__ import annotations

from decimal import Decimal
from typing import Annotated, Literal

from pydantic import BaseModel, Field, model_validator

from app.core.platform_ops_constants import NOTE_MAX
from app.core.usage_limits import (
    LIMIT_KEYS,
    LimitMode,
    Source,
    UsageLimit,
    limit_error,
    max_for,
    step_for,
)
from app.schemas.common import StrictModel

LimitKey = Literal[
    "document_pages_read",
    "messages_analysed",
    "ai_drafts",
    "autonomous_actions",
    "assistant_questions",
    "voice_minutes",
    "ai_managed_records",
    "external_agent_calls",
    "tracked_containers",
    "seats",
]
Reason = Annotated[str, Field(min_length=1, max_length=NOTE_MAX)]


class _LimitFields(StrictModel):
    key: LimitKey
    # None = unlimited.
    limit: Decimal | None = Field(default=None, ge=0, le=1_000_000)
    mode: LimitMode = LimitMode.ALERT_ONLY

    @model_validator(mode="after")
    def _check(self) -> _LimitFields:
        if self.limit is not None and (why := limit_error(self.key, self.limit)) is not None:
            raise ValueError(
                f"{self.key}: limit must be between 0 and {max_for(self.key)} in steps of "
                f"{step_for(self.key)} ({why})"
            )
        return self

    def value(self) -> UsageLimit:
        return UsageLimit(self.limit, self.mode)


class OpsLimitDefault(_LimitFields):
    """One platform default; keys not listed are unlimited."""


class OpsLimitDefaultsUpdate(StrictModel):
    limits: list[OpsLimitDefault] = Field(max_length=len(LIMIT_KEYS))
    reason: Reason

    @model_validator(mode="after")
    def _unique(self) -> OpsLimitDefaultsUpdate:
        keys = [x.key for x in self.limits]
        if len(set(keys)) != len(keys):
            raise ValueError("each limit may be listed once")
        return self


class OpsLimitWrite(_LimitFields):
    """One workspace override. `inherit` removes the override (the platform default applies
    again); otherwise `limit` null = unlimited for this workspace."""

    inherit: bool = False

    @model_validator(mode="after")
    def _inherit_is_alone(self) -> OpsLimitWrite:
        if self.inherit and (self.limit is not None or self.mode is not LimitMode.ALERT_ONLY):
            raise ValueError("inherit cannot be combined with a limit or a mode")
        return self


class OpsLimitsWrite(StrictModel):
    limits: list[OpsLimitWrite] = Field(min_length=1, max_length=len(LIMIT_KEYS))
    reason: Reason

    @model_validator(mode="after")
    def _unique(self) -> OpsLimitsWrite:
        keys = [x.key for x in self.limits]
        if len(set(keys)) != len(keys):
            raise ValueError("each limit may be listed once")
        return self


class OpsLimitDefaultRead(BaseModel):
    key: LimitKey
    unit: str
    limit: Decimal | None
    mode: LimitMode


class OpsLimitDefaultsRead(BaseModel):
    limits: list[OpsLimitDefaultRead] = Field(description="All ten keys; null limit = unlimited.")
    is_default: bool = Field(description="True while no platform default has been saved.")


class OpsLimitRead(BaseModel):
    key: LimitKey
    unit: str
    limit: Decimal | None
    mode: LimitMode
    source: Source
    # Meters: this month's usage. Seats: active members.
    used: Decimal
    # The cap is reached and its mode is `pause`.
    paused: bool
    # A workspace override exists for this key (else the platform default applies).
    overridden: bool


class OpsLimitsRead(BaseModel):
    period: str
    limits: list[OpsLimitRead] = Field(description="All ten keys.")

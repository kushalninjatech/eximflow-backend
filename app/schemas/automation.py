"""Automations screen: each automation's stats, its autonomy policies and level suggestions."""

from __future__ import annotations

import uuid
from datetime import datetime
from decimal import Decimal
from typing import Annotated, Any

from pydantic import BaseModel, Field, model_validator

from app.core.approval_constants import ActionType, AutomationKey, AutonomyLevel, RecipientClass
from app.core.constants import Channel
from app.schemas.common import CurrencyCode, Decimal4, DecimalIn, PositiveMoney, StrictModel


class PolicyConditions(StrictModel):
    """Optional narrowing of a policy. Unset fields don't restrict."""

    channels: Annotated[list[Channel], Field(min_length=1, max_length=4)] | None = None
    party_ids: Annotated[list[uuid.UUID], Field(min_length=1, max_length=200)] | None = None
    max_amount: PositiveMoney | None = None
    currency: CurrencyCode | None = None

    @model_validator(mode="after")
    def _amount_has_currency(self) -> PolicyConditions:
        if (self.max_amount is None) != (self.currency is None):
            raise ValueError("Set the maximum amount and its currency together.")
        return self

    def to_json(self) -> dict[str, Any]:
        out: dict[str, Any] = {}
        if self.channels is not None:
            out["channels"] = [c.value for c in self.channels]
        if self.party_ids is not None:
            out["party_ids"] = sorted({str(p) for p in self.party_ids})
        if self.max_amount is not None and self.currency is not None:
            out["max_amount"] = format(self.max_amount.quantize(Decimal("0.0001")), "f")
            out["currency"] = self.currency
        return out


class PolicyWrite(StrictModel):
    action_type: ActionType
    recipient_class: RecipientClass
    level: AutonomyLevel
    confidence_threshold: (
        Annotated[DecimalIn, Field(ge=0, le=1, max_digits=5, decimal_places=4)] | None
    ) = None
    conditions: PolicyConditions = Field(default_factory=PolicyConditions)


class PolicyStats(BaseModel):
    consecutive_approved_as_is: int
    approved_as_is_total: int
    edited_total: int
    rejected_total: int
    last_rejection_at: datetime | None
    last_decision_at: datetime | None


class LevelSuggestionRead(BaseModel):
    direction: str
    to_level: AutonomyLevel
    message: str


class PolicyRead(BaseModel):
    id: uuid.UUID
    automation: AutomationKey
    action_type: ActionType
    action_label: str
    recipient_class: RecipientClass
    recipient_class_label: str
    level: AutonomyLevel
    level_label: str
    conditions: dict[str, Any]
    confidence_threshold: Decimal4 | None
    stats: PolicyStats
    suggestion: LevelSuggestionRead | None
    version: int
    updated_at: datetime


class AutomationStats(BaseModel):
    today: int
    pending: int
    # Human decisions in the last 30 days.
    decided: int
    # Share of decisions approved (with or without edits) / approved without edits. None: no data.
    accuracy: Decimal4 | None
    approved_as_is: Decimal4 | None
    # Actions done on their own under a policy in the last 30 days.
    automatic: int


class AutomationRead(BaseModel):
    key: AutomationKey
    name: str
    # The most permissive level any of its policies allows.
    level: AutonomyLevel
    level_label: str
    action_types: list[ActionType]
    stats: AutomationStats
    policies: list[PolicyRead]


def ratio(part: int, whole: int) -> Decimal | None:
    if whole <= 0:
        return None
    return (Decimal(part) / Decimal(whole)).quantize(Decimal("0.0001"))


class AutonomySuggestionRead(BaseModel):
    """Earned autonomy (BUILD_PROMPT §10): a suggested level change for one exact policy. It is
    only ever a suggestion; a person applies it with `PUT /automations/{key}/policy`."""

    policy_id: uuid.UUID
    automation: AutomationKey
    automation_name: str
    action_type: ActionType
    action_label: str
    recipient_class: RecipientClass
    level: AutonomyLevel
    direction: str
    to_level: AutonomyLevel
    message: str
    consecutive_approved_as_is: int
    rejected_total: int

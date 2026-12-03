"""Automations screen: each automation's stats, its autonomy policies and level suggestions."""

from __future__ import annotations

import uuid
from datetime import datetime
from decimal import Decimal
from typing import Annotated, Any, Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator
from pydantic.alias_generators import to_camel

from app.core.approval_constants import (
    ActionType,
    AutomationKey,
    AutonomyLevel,
    RecipientClass,
    RejectReasonCode,
)
from app.core.autonomy_gates import MAX_WORKSPACE_DAILY_CAP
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
    # At most this many automatic actions a day (ADR 0210 §5.1): no higher than the gate's cap.
    # Unset keeps the stored value, or takes the gate's cap when the level is raised.
    max_auto_per_day: Annotated[int, Field(ge=1, le=MAX_WORKSPACE_DAILY_CAP)] | None = None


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
    # Earned autonomy v2 (ADR 0213).
    max_auto_per_day: int | None = None
    demoted_at: datetime | None = None
    demoted_reason: str | None = None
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


# ---------------------------------------------------------------- readiness (ADR 0210 §5.4)


class GateRead(BaseModel):
    """One row of the gate table (ADR 0210 §5.1). Field names follow the frontend's `Gate`
    catalogue type (camelCase), so the readiness row's gate and the catalogue are one shape."""

    model_config = ConfigDict(alias_generator=to_camel, populate_by_name=True)

    order: int
    max_level: AutonomyLevel
    min_samples: int
    # Wilson 95% lower bound of the approve-as-is / shadow-match rate it needs.
    min_lower_bound: Decimal4
    # pass^5 on the job's golden set it needs.
    min_golden: Decimal4
    cap_per_day: int


class GateEvidenceRead(BaseModel):
    """What this workspace has shown for one action and recipient class (last 90 days)."""

    # Shadow comparisons plus human decisions.
    samples: int
    # Wilson 95% lower bound of approve-as-is / shadow match; None with no samples.
    lower_bound: Decimal4 | None
    # Critical errors among the last 200 items (shadow and real).
    critical_errors: int
    last_critical_at: datetime | None
    # pass^5 on the job's golden set; None when the suite was not run.
    golden_pass5: Decimal4 | None


class MeasuredRate(BaseModel):
    """A rate with its sample size and Wilson 95% interval; None values when n is 0."""

    value: Decimal4 | None
    n: int
    lower: Decimal4 | None
    upper: Decimal4 | None


class ReadinessExampleRead(BaseModel):
    id: uuid.UUID
    at: datetime
    summary: str
    outcome: Literal["approved", "edited", "rejected", "shadow_match", "shadow_miss"]
    approval_id: uuid.UUID | None


class ReadinessRowRead(BaseModel):
    action_type: ActionType
    recipient_class: RecipientClass
    level: AutonomyLevel
    # None: no gate, so this pair can never run on its own.
    gate: GateRead | None
    evidence: GateEvidenceRead
    # Proposals in the last 30 days.
    volume_30d: int
    approve_as_is: MeasuredRate
    edit_rate: MeasuredRate
    reject_rate: MeasuredRate
    rejects_by_reason: dict[RejectReasonCode, int]
    undo_count: int
    shadow_agreement: MeasuredRate
    # Not measured yet: always None rather than an invented number.
    coverage: Decimal4 | None = None
    median_minutes_ai: float | None = None
    median_minutes_person: float | None = None
    cost_per_item_usd: Decimal4 | None = None
    examples: Annotated[list[ReadinessExampleRead], Field(max_length=5)]


class AutomationReadinessRead(BaseModel):
    automation: AutomationKey
    as_of: datetime
    rows: list[ReadinessRowRead]

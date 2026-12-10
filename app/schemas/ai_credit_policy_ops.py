"""The AI credit policy in `/ops/v1` (#741, ADR 0760): platform defaults, one workspace's
override and effective policy, and adding a platform-wide rate-card row. Policy numbers,
workspace ids/names and operator emails only; never business records.

Validation is a typo guard, never a business limit (owner rule): the grant is bounded by
`MAX_CREDIT` (1,000,000)."""

from __future__ import annotations

from datetime import datetime
from decimal import Decimal
from typing import Annotated, Literal

from pydantic import AwareDatetime, BaseModel, Field

from app.core.ai_credit_policy import (
    MAX_RUNAWAY_MULTIPLE,
    MULTIPLE_PLACES,
    RATIO_PLACES,
    AtZeroMode,
    CreditPolicy,
    CreditPolicyOverride,
)
from app.core.ai_credits import CREDIT_PLACES, MAX_CREDIT
from app.core.ai_usage import Meter
from app.schemas.ai_credits_ops import OpsCreditRateRead, OpsWorkspaceRef
from app.schemas.common import StrictModel

__all__ = [
    "CreditPolicyOverrideRead",
    "CreditPolicyRead",
    "OpsCreditPolicyDefaultsRead",
    "OpsCreditPolicyDefaultsUpdate",
    "OpsCreditPolicyOverrideUpdate",
    "OpsCreditRateCreate",
    "OpsCreditRateRead",
    "OpsWorkspaceCreditPolicyRead",
    "OpsWorkspaceRef",
]

Credits = Annotated[Decimal, Field(ge=0, le=MAX_CREDIT, decimal_places=4, allow_inf_nan=False)]
Multiple = Annotated[
    Decimal, Field(ge=1, le=MAX_RUNAWAY_MULTIPLE, decimal_places=2, allow_inf_nan=False)
]
Ratio = Annotated[Decimal, Field(ge=0, lt=1, decimal_places=4, allow_inf_nan=False)]
PolicySource = Literal["workspace", "platform"]


def _opt(value: Decimal | None, places: Decimal) -> Decimal | None:
    return value.quantize(places) if value is not None else None


class CreditPolicyRead(BaseModel):
    monthly_grant: Decimal
    rollover: bool
    at_zero: AtZeroMode
    runaway_multiple: Decimal
    low_ratio: Decimal
    pauses_at_zero: bool

    @classmethod
    def of(cls, policy: CreditPolicy) -> CreditPolicyRead:
        return cls(
            monthly_grant=policy.monthly_grant.quantize(CREDIT_PLACES),
            rollover=policy.rollover,
            at_zero=policy.at_zero,
            runaway_multiple=policy.runaway_multiple.quantize(MULTIPLE_PLACES),
            low_ratio=policy.low_ratio.quantize(RATIO_PLACES),
            pauses_at_zero=policy.pauses_at_zero,
        )


class OpsCreditPolicyDefaultsRead(BaseModel):
    policy: CreditPolicyRead
    # True when no `platform_settings` row exists (the code defaults apply).
    is_default: bool
    updated_at: datetime | None
    updated_by_email: str | None


class OpsCreditPolicyDefaultsUpdate(StrictModel):
    """Every field required: the whole platform default."""

    monthly_grant: Credits
    rollover: bool
    at_zero: AtZeroMode
    runaway_multiple: Multiple
    low_ratio: Ratio

    def policy(self) -> CreditPolicy:
        return CreditPolicy(
            monthly_grant=self.monthly_grant,
            rollover=self.rollover,
            at_zero=self.at_zero,
            runaway_multiple=self.runaway_multiple,
            low_ratio=self.low_ratio,
        )


class CreditPolicyOverrideRead(BaseModel):
    monthly_grant: Decimal | None
    rollover: bool | None
    at_zero: AtZeroMode | None
    runaway_multiple: Decimal | None
    low_ratio: Decimal | None
    note: str | None

    @classmethod
    def of(cls, override: CreditPolicyOverride, note: str | None) -> CreditPolicyOverrideRead:
        return cls(
            monthly_grant=_opt(override.monthly_grant, CREDIT_PLACES),
            rollover=override.rollover,
            at_zero=override.at_zero,
            runaway_multiple=_opt(override.runaway_multiple, MULTIPLE_PLACES),
            low_ratio=_opt(override.low_ratio, RATIO_PLACES),
            note=note,
        )


class OpsWorkspaceCreditPolicyRead(BaseModel):
    workspace: OpsWorkspaceRef
    # None: no override row (everything inherits the platform default).
    override: CreditPolicyOverrideRead | None
    effective: CreditPolicyRead
    # One entry per policy field: where its effective value comes from.
    sources: dict[str, PolicySource]
    # 0 when there is no override row.
    version: int
    updated_at: datetime | None
    updated_by_email: str | None


class OpsCreditPolicyOverrideUpdate(StrictModel):
    """A full replace: every policy field must be present; null inherits the platform default."""

    monthly_grant: Credits | None
    rollover: bool | None
    at_zero: AtZeroMode | None
    runaway_multiple: Multiple | None
    low_ratio: Ratio | None
    note: str | None = Field(default=None, max_length=500)

    def override(self) -> CreditPolicyOverride:
        return CreditPolicyOverride(
            monthly_grant=self.monthly_grant,
            rollover=self.rollover,
            at_zero=self.at_zero,
            runaway_multiple=self.runaway_multiple,
            low_ratio=self.low_ratio,
        )


class OpsCreditRateCreate(StrictModel):
    """A new platform-wide rate for one meter, effective now (no `effective_from`) or later,
    never in the past (at most 60 s back for clock skew, at most 366 days ahead)."""

    meter: Meter
    credits_per_unit: Annotated[
        Decimal, Field(ge=0, le=10000, decimal_places=4, allow_inf_nan=False)
    ]
    effective_from: AwareDatetime | None = None
    note: str = Field(min_length=1, max_length=500)

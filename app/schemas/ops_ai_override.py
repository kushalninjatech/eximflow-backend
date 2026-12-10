"""The platform AI override of one workspace (`/ops/v1/workspaces/{id}/ai-override`, #716,
ADR 0706): all AI, or chosen AI features, off above the workspace's own settings."""

from __future__ import annotations

from datetime import datetime
from typing import Literal, Self

from pydantic import BaseModel, Field, model_validator

from app.core.ai_features import AIFeature
from app.schemas.common import StrictModel

OverrideMode = Literal["none", "all_off", "features_off"]
REASON_MAX = 500


class OpsAIOverrideWrite(StrictModel):
    """`none` clears the override; `all_off` turns every AI feature off; `features_off` the ones
    listed. `features` is required (non-empty) for `features_off` and empty otherwise; `reason`
    (1..500, trimmed) is required unless the mode is `none`."""

    mode: OverrideMode
    features: list[AIFeature] = Field(default_factory=list)
    reason: str | None = Field(default=None, max_length=REASON_MAX)

    @model_validator(mode="after")
    def _shape(self) -> Self:
        if self.mode == "features_off" and not self.features:
            raise ValueError("features: list at least one feature to turn off")
        if self.mode != "features_off" and self.features:
            raise ValueError("features: only for mode features_off")
        self.features = list(dict.fromkeys(self.features))
        self.reason = (self.reason or "").strip() or None
        if self.mode != "none" and self.reason is None:
            raise ValueError("reason: required to set an override")
        return self


class OpsAIOverrideRead(BaseModel):
    mode: OverrideMode
    features: list[AIFeature]
    reason: str | None
    set_at: datetime | None
    set_by_email: str | None


NO_OVERRIDE = OpsAIOverrideRead(
    mode="none", features=[], reason=None, set_at=None, set_by_email=None
)

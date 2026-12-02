"""AI feature switches (ADR 0080): the effective state of each feature and why."""

from __future__ import annotations

import uuid
from datetime import datetime

from pydantic import BaseModel

from app.core.ai_features import AIFeature, AIMode, FeatureReason
from app.schemas.common import StrictModel


class AIFeatureRead(BaseModel):
    key: AIFeature
    name: str
    description: str
    # Effective: the feature is `on` (the deployment allows it and the workspace has not turned
    # it off or set it to measure in the background).
    enabled: bool
    # Effective mode (ADR 0212): `off`, `shadow` (runs unseen and is measured) or `on`.
    mode: AIMode
    mode_label: str
    reason: FeatureReason
    reason_label: str
    # What the deployment allows; the workspace switch only works within it.
    deployment_enabled: bool
    deployment_mode: AIMode
    # The workspace's own switch (true when never set) and mode (`on` when never set).
    workspace_enabled: bool
    workspace_mode: AIMode
    # Whether this workspace can turn it on (the deployment allows it).
    can_enable: bool
    # Whether its work can run in shadow mode.
    shadow_supported: bool
    # What a person does by hand while the feature is off.
    manual: str
    updated_at: datetime | None = None
    updated_by: uuid.UUID | None = None


class AIFeaturesRead(BaseModel):
    """`GET /ai/features`: the workspace-wide AI switch and every feature."""

    enabled: bool
    mode: AIMode
    mode_label: str
    reason: FeatureReason
    reason_label: str
    deployment_enabled: bool
    # `AI_DEFAULT_MODE` (or `off` when AI is off for the deployment).
    deployment_mode: AIMode
    workspace_enabled: bool
    workspace_mode: AIMode
    features: list[AIFeatureRead]


class AIFeatureUpdate(StrictModel):
    """`enabled` (on/off, ADR 0080) or `mode` (`off|shadow|on`, ADR 0212); if both, they agree."""

    enabled: bool | None = None
    mode: AIMode | None = None

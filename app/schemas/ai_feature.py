"""AI feature switches (ADR 0080): the effective state of each feature and why."""

from __future__ import annotations

import uuid
from datetime import datetime

from pydantic import BaseModel

from app.core.ai_features import AIFeature, FeatureReason
from app.schemas.common import StrictModel


class AIFeatureRead(BaseModel):
    key: AIFeature
    name: str
    description: str
    # Effective: the deployment allows it and the workspace has not turned it off.
    enabled: bool
    reason: FeatureReason
    reason_label: str
    # What the deployment allows; the workspace switch only works within it.
    deployment_enabled: bool
    # The workspace's own switch (true when never set).
    workspace_enabled: bool
    # Whether this workspace can turn it on (the deployment allows it).
    can_enable: bool
    # What a person does by hand while the feature is off.
    manual: str
    updated_at: datetime | None = None
    updated_by: uuid.UUID | None = None


class AIFeaturesRead(BaseModel):
    """`GET /ai/features`: the workspace-wide AI switch and every feature."""

    enabled: bool
    reason: FeatureReason
    reason_label: str
    deployment_enabled: bool
    workspace_enabled: bool
    features: list[AIFeatureRead]


class AIFeatureUpdate(StrictModel):
    enabled: bool

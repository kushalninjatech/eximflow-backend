"""AI feature switches (ADR 0080): what is on for this workspace and why; owners and admins turn
features off (or back on, within what the deployment allows). Thin."""

from __future__ import annotations

from typing import Annotated, Final

from fastapi import APIRouter, Depends, Path

from app.api.deps import get_ai_feature_service, require
from app.api.screens import screens
from app.core.permissions import Permission
from app.schemas.ai_feature import AIFeaturesRead, AIFeatureUpdate
from app.services.ai_feature_service import AIFeatureService

router = APIRouter(prefix="/ai", tags=["ai features"])

Service = Annotated[AIFeatureService, Depends(get_ai_feature_service)]
FeatureKey = Annotated[str, Path(pattern=r"^[a-z_]{1,40}$", description="A feature key, or `all`.")]


@router.get(
    "/features",
    response_model=AIFeaturesRead,
    dependencies=[Depends(require(Permission.TENANT_READ))],
    openapi_extra=screens("AI-06", "SET-01"),
)
async def list_ai_features(service: Service) -> AIFeaturesRead:
    """Every AI feature's effective state for this workspace, why, and the manual way."""
    return await service.overview()


@router.put(
    "/features/{key}",
    response_model=AIFeaturesRead,
    dependencies=[Depends(require(Permission.SETTINGS_MANAGE))],
    openapi_extra=screens("AI-06", "SET-01"),
)
async def set_ai_feature(
    key: FeatureKey, body: AIFeatureUpdate, service: Service
) -> AIFeaturesRead:
    """Turn a feature (or `all`) on or off, or set it to measure in the background
    (`{"mode": "shadow"}`, ADR 0212). Anything above what the deployment allows is refused
    (409 `ai_feature_unavailable`); `shadow` for a feature that can't run unseen is 409
    `ai_shadow_unsupported`."""
    return await service.set(key, body.enabled, mode=body.mode)


# Where app/api/v1/router.py includes this module's routers (#799).
ROUTER_ORDER: Final[int] = 490

"""The platform AI override of one workspace (#716, ADR 0706): operators turn all AI, or chosen
AI features, off for one workspace, above its own AI settings. Behind the router-level operator
guard; any operator reads, writes need role `operator` (the default for writes)."""

from __future__ import annotations

import uuid
from typing import Annotated

from fastapi import APIRouter, Depends

from app.api.deps import get_session_factory
from app.api.ops.deps import get_operator
from app.db.session import SessionMaker
from app.schemas.ops_ai_override import OpsAIOverrideRead, OpsAIOverrideWrite
from app.schemas.platform_ops import Operator
from app.services.ops_ai_override_service import OpsAIOverrideService

router = APIRouter()

# 404 `workspace_not_found` (problem+json) is derived from the `tenant_id` path parameter by
# `app/api/openapi.py`.


def get_ops_ai_override_service(
    operator: Operator = Depends(get_operator),
    sessions: SessionMaker = Depends(get_session_factory),
) -> OpsAIOverrideService:
    return OpsAIOverrideService(sessions, operator)


Service = Annotated[OpsAIOverrideService, Depends(get_ops_ai_override_service)]


@router.get(
    "/workspaces/{tenant_id}/ai-override",
    response_model=OpsAIOverrideRead,
    summary="Read a workspace's platform AI override",
)
async def ops_get_ai_override(tenant_id: uuid.UUID, service: Service) -> OpsAIOverrideRead:
    """`none`, `all_off` or `features_off` (with the features), the reason, when and by whom."""
    return await service.get(tenant_id)


@router.put(
    "/workspaces/{tenant_id}/ai-override",
    response_model=OpsAIOverrideRead,
    summary="Turn all AI or chosen AI features off for a workspace, or clear the override",
)
async def ops_put_ai_override(
    tenant_id: uuid.UUID, body: OpsAIOverrideWrite, service: Service
) -> OpsAIOverrideRead:
    """Above the workspace's own AI settings: its members see the feature off with reason
    `platform_override`; manual work carries on. `mode: none` restores the workspace's own
    settings. A reason is required to set an override."""
    return await service.put(tenant_id, body)

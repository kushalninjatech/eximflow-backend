"""Usage limits for platform operators (#717, ADR 0763): the platform defaults and one
workspace's overrides, for the nine AI meters (monthly) and seats. No cap by default. Behind the
router-level operator guard; writes need role `operator`."""

from __future__ import annotations

import uuid
from typing import Annotated

from fastapi import APIRouter, Depends

from app.api.deps import get_session_factory
from app.api.ops.deps import get_operator
from app.db.session import SessionMaker
from app.schemas.ops_limits import (
    OpsLimitDefaultsRead,
    OpsLimitDefaultsUpdate,
    OpsLimitsRead,
    OpsLimitsWrite,
)
from app.schemas.platform_ops import Operator
from app.services.ops_limits_service import OpsLimitsService

router = APIRouter()

# 404 `workspace_not_found` (problem+json) is derived from the `tenant_id` path parameter by
# `app/api/openapi.py`; declaring it here too would add a second, plain-JSON content type.


def get_ops_limits_service(
    operator: Operator = Depends(get_operator),
    sessions: SessionMaker = Depends(get_session_factory),
) -> OpsLimitsService:
    return OpsLimitsService(sessions, operator)


Service = Annotated[OpsLimitsService, Depends(get_ops_limits_service)]


@router.get(
    "/limits/defaults",
    response_model=OpsLimitDefaultsRead,
    summary="Read the platform usage limit defaults",
)
async def get_limit_defaults(service: Service) -> OpsLimitDefaultsRead:
    """All ten keys (nine AI meters, monthly, and seats). A null limit is unlimited, the default."""
    return await service.get_defaults()


@router.put(
    "/limits/defaults",
    response_model=OpsLimitDefaultsRead,
    summary="Change the platform usage limit defaults",
)
async def put_limit_defaults(
    body: OpsLimitDefaultsUpdate, service: Service
) -> OpsLimitDefaultsRead:
    """Replaces the defaults; a key not listed is unlimited. `mode` is `alert_only` (default) or
    `pause`."""
    return await service.set_defaults(body)


@router.get(
    "/workspaces/{tenant_id}/limits",
    response_model=OpsLimitsRead,
    summary="Read a workspace's effective usage limits",
)
async def get_workspace_limits(tenant_id: uuid.UUID, service: Service) -> OpsLimitsRead:
    """Per key: the effective limit and mode, whether it comes from this workspace's override or
    the platform default, and this month's usage (seats: active members)."""
    return await service.get_workspace(tenant_id)


@router.put(
    "/workspaces/{tenant_id}/limits",
    response_model=OpsLimitsRead,
    summary="Set or remove a workspace's usage limit overrides",
)
async def put_workspace_limits(
    tenant_id: uuid.UUID, body: OpsLimitsWrite, service: Service
) -> OpsLimitsRead:
    """Each listed key: a limit and mode, null limit for unlimited, or `inherit` to remove the
    override. Keys not listed are unchanged."""
    return await service.set_workspace(tenant_id, body)

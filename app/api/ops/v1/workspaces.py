"""Workspaces for platform operators (#715, ADR 0704): list, detail, suspend and resume.
Behind the router-level operator guard; suspend and resume need role `operator` (the default
for writes). No business records are returned."""

from __future__ import annotations

import uuid
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, Query

from app.api.deps import get_session_factory
from app.api.ops.deps import get_operator
from app.db.session import SessionMaker
from app.schemas.ops_workspaces import (
    OpsWorkspaceDetail,
    OpsWorkspaceResume,
    OpsWorkspaceRow,
    OpsWorkspaceSuspend,
)
from app.schemas.platform_ops import Operator
from app.services.ops_workspace_service import OpsWorkspaceService

router = APIRouter()


def get_ops_workspace_service(
    sessions: SessionMaker = Depends(get_session_factory),
) -> OpsWorkspaceService:
    return OpsWorkspaceService(sessions)


Service = Annotated[OpsWorkspaceService, Depends(get_ops_workspace_service)]
Op = Annotated[Operator, Depends(get_operator)]


@router.get(
    "/workspaces",
    response_model=list[OpsWorkspaceRow],
    summary="List workspaces with plan, hold, members and credits",
)
async def ops_list_workspaces(
    service: Service,
    q: Annotated[str | None, Query(max_length=80)] = None,
    hold: Literal["none", "pending_approval", "suspended", "declined", "any"] = "any",
    include_deleted: bool = False,
    limit: Annotated[int, Query(ge=1, le=500)] = 200,
) -> list[OpsWorkspaceRow]:
    """Newest first; held and pending workspaces included, deleted ones only on request."""
    return await service.list(q=q, hold=hold, include_deleted=include_deleted, limit=limit)


@router.get(
    "/workspaces/{tenant_id}",
    response_model=OpsWorkspaceDetail,
    summary="Read one workspace: members, credits and this month's AI usage",
)
async def ops_get_workspace(tenant_id: uuid.UUID, service: Service) -> OpsWorkspaceDetail:
    return await service.detail(tenant_id)


@router.post(
    "/workspaces/{tenant_id}/suspend",
    response_model=OpsWorkspaceDetail,
    summary="Suspend a workspace",
)
async def ops_suspend_workspace(
    tenant_id: uuid.UUID, body: OpsWorkspaceSuspend, operator: Op, service: Service
) -> OpsWorkspaceDetail:
    """Members are locked out at once; their data is kept. The reason stays internal."""
    return await service.suspend(operator, tenant_id, body.reason)


@router.post(
    "/workspaces/{tenant_id}/resume",
    response_model=OpsWorkspaceDetail,
    summary="Resume a suspended workspace",
)
async def ops_resume_workspace(
    tenant_id: uuid.UUID, body: OpsWorkspaceResume, operator: Op, service: Service
) -> OpsWorkspaceDetail:
    return await service.resume(operator, tenant_id, body.note)

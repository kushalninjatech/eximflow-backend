"""Approvals queue and decisions (BUILD_PROMPT §5, §10). Thin: validate, call the service."""

from __future__ import annotations

import uuid
from typing import Annotated, Final, Literal

from fastapi import APIRouter, Depends, Query, Response

from app.api.deps import get_approval_service, require
from app.api.screens import screens
from app.core.approval_constants import ApprovalStatus, ApprovalTab, AutomationKey
from app.core.http import etag_for
from app.core.permissions import Permission
from app.schemas.approval import ApprovalPage, ApprovalRead, ApproveRequest, RejectRequest
from app.schemas.auth import CurrentUser
from app.services.approval_service import ApprovalService

# The deciding member (role + approval limit) is needed by the service, not just checked.
DECIDE = require(Permission.APPROVALS_DECIDE)

router = APIRouter(prefix="/approvals", tags=["approvals"])

READ = [Depends(require(Permission.TRADE_READ))]


@router.get(
    "",
    response_model=ApprovalPage,
    dependencies=READ,
    openapi_extra=screens("AI-02", "AI-03", "AI-04", "AI-05", "AI-06"),
)
async def list_approvals(
    status: ApprovalStatus | Literal["all"] = ApprovalStatus.PENDING,
    automation: AutomationKey | None = None,
    tab: ApprovalTab = ApprovalTab.ALL,
    cursor: str | None = None,
    limit: Annotated[int | None, Query(ge=1, le=200)] = None,
    service: ApprovalService = Depends(get_approval_service),
) -> ApprovalPage:
    return await service.list(
        status=None if status == "all" else ApprovalStatus(status),
        automation=automation,
        tab=tab,
        cursor=cursor,
        limit=limit,
    )


@router.get(
    "/{approval_id}",
    response_model=ApprovalRead,
    dependencies=READ,
    openapi_extra=screens("AI-02", "AI-03", "AI-04", "AI-05", "AI-06"),
)
async def get_approval(
    approval_id: uuid.UUID,
    response: Response,
    service: ApprovalService = Depends(get_approval_service),
) -> ApprovalRead:
    approval = await service.get(approval_id)
    response.headers["ETag"] = etag_for(approval.version)
    return approval


@router.post(
    "/{approval_id}/approve",
    response_model=ApprovalRead,
    openapi_extra=screens("AI-02", "AI-03", "AI-04", "AI-05", "AI-06"),
)
async def approve(
    approval_id: uuid.UUID,
    body: ApproveRequest,
    response: Response,
    actor: CurrentUser = Depends(DECIDE),
    service: ApprovalService = Depends(get_approval_service),
) -> ApprovalRead:
    approval = await service.approve(approval_id, body, actor)
    response.headers["ETag"] = etag_for(approval.version)
    return approval


@router.post(
    "/{approval_id}/reject",
    response_model=ApprovalRead,
    openapi_extra=screens("AI-02", "AI-03", "AI-04", "AI-05", "AI-06"),
)
async def reject(
    approval_id: uuid.UUID,
    body: RejectRequest,
    response: Response,
    actor: CurrentUser = Depends(DECIDE),
    service: ApprovalService = Depends(get_approval_service),
) -> ApprovalRead:
    approval = await service.reject(approval_id, body, actor)
    response.headers["ETag"] = etag_for(approval.version)
    return approval


# Where app/api/v1/router.py includes this module's routers (#799).
ROUTER_ORDER: Final[int] = 470

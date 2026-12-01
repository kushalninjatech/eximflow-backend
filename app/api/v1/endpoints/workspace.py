"""The caller, their workspace (company settings) and its members."""

from __future__ import annotations

import uuid

from fastapi import APIRouter, Depends, status

from app.api.deps import (
    get_current_user,
    get_data_rights_service,
    get_tenant_service,
    require,
)
from app.api.ratelimits import sensitive_action_limit
from app.api.screens import screens
from app.core.permissions import Permission
from app.schemas.auth import CurrentUser, MemberRead, MemberUpdate, MeRead, TenantRead, TenantUpdate
from app.schemas.data_rights import DataRequestRead, WorkspaceDeleteRequest
from app.services.data_rights_service import DataRightsService
from app.services.tenant_service import TenantService

router = APIRouter(tags=["workspace"])

members_manager = require(Permission.MEMBERS_MANAGE)


@router.get("/me", response_model=MeRead, openapi_extra=screens("ONB-01", "SET-02"))
async def me(
    current: CurrentUser = Depends(get_current_user),
    service: TenantService = Depends(get_tenant_service),
) -> MeRead:
    return await service.me(current)


@router.get(
    "/workspace",
    response_model=TenantRead,
    dependencies=[Depends(require(Permission.TENANT_READ))],
    openapi_extra=screens("ONB-01", "SET-02"),
)
async def get_workspace(service: TenantService = Depends(get_tenant_service)) -> TenantRead:
    return await service.get()


@router.patch(
    "/workspace",
    response_model=TenantRead,
    dependencies=[Depends(require(Permission.SETTINGS_MANAGE))],
    openapi_extra=screens("ONB-01", "SET-02"),
)
async def update_workspace(
    body: TenantUpdate, service: TenantService = Depends(get_tenant_service)
) -> TenantRead:
    return await service.update(body)


@router.get(
    "/workspace/members",
    response_model=list[MemberRead],
    dependencies=[Depends(require(Permission.TENANT_READ))],
    openapi_extra=screens("SET-06"),
)
async def list_members(service: TenantService = Depends(get_tenant_service)) -> list[MemberRead]:
    return await service.members()


@router.patch(
    "/workspace/members/{membership_id}",
    response_model=MemberRead,
    dependencies=[Depends(sensitive_action_limit("members"))],
    openapi_extra=screens("SET-06"),
)
async def update_member(
    membership_id: uuid.UUID,
    body: MemberUpdate,
    current: CurrentUser = Depends(members_manager),
    service: TenantService = Depends(get_tenant_service),
) -> MemberRead:
    return await service.update_member(current, membership_id, body)


# ---------------------------------------------------------------- data rights (ADR 0068)

data_owner = [Depends(require(Permission.WORKSPACE_DATA)), Depends(sensitive_action_limit("data"))]


@router.post(
    "/workspace/export",
    response_model=DataRequestRead,
    status_code=status.HTTP_202_ACCEPTED,
    dependencies=data_owner,
)
async def export_workspace(
    service: DataRightsService = Depends(get_data_rights_service),
) -> DataRequestRead:
    """Start an export of every record and file in the workspace (owner only). Poll the request;
    when it is `ready` it carries a short-lived download link."""
    return await service.request_export()


@router.post(
    "/workspace/delete",
    response_model=DataRequestRead,
    status_code=status.HTTP_202_ACCEPTED,
    dependencies=data_owner,
)
async def delete_workspace(
    body: WorkspaceDeleteRequest,
    service: DataRightsService = Depends(get_data_rights_service),
) -> DataRequestRead:
    """Schedule deletion of the workspace after the grace period (owner only; type the workspace
    name to confirm). Statutory documents are kept until their retention date."""
    return await service.request_delete(body)


@router.post("/workspace/delete/cancel", response_model=DataRequestRead, dependencies=data_owner)
async def cancel_workspace_delete(
    service: DataRightsService = Depends(get_data_rights_service),
) -> DataRequestRead:
    return await service.cancel_delete()


@router.get(
    "/workspace/data-requests",
    response_model=list[DataRequestRead],
    dependencies=[Depends(require(Permission.WORKSPACE_DATA))],
)
async def list_data_requests(
    service: DataRightsService = Depends(get_data_rights_service),
) -> list[DataRequestRead]:
    return await service.list()


@router.get(
    "/workspace/data-requests/{request_id}",
    response_model=DataRequestRead,
    dependencies=[Depends(require(Permission.WORKSPACE_DATA))],
)
async def get_data_request(
    request_id: uuid.UUID, service: DataRightsService = Depends(get_data_rights_service)
) -> DataRequestRead:
    return await service.get(request_id)

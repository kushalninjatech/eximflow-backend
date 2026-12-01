"""The caller, their workspace (company settings) and its members."""

from __future__ import annotations

import uuid

from fastapi import APIRouter, Depends

from app.api.deps import get_current_user, get_tenant_service, require
from app.api.ratelimits import sensitive_action_limit
from app.core.permissions import Permission
from app.schemas.auth import CurrentUser, MemberRead, MemberUpdate, MeRead, TenantRead, TenantUpdate
from app.services.tenant_service import TenantService

router = APIRouter(tags=["workspace"])

members_manager = require(Permission.MEMBERS_MANAGE)


@router.get("/me", response_model=MeRead)
async def me(
    current: CurrentUser = Depends(get_current_user),
    service: TenantService = Depends(get_tenant_service),
) -> MeRead:
    return await service.me(current)


@router.get(
    "/workspace", response_model=TenantRead, dependencies=[Depends(require(Permission.TENANT_READ))]
)
async def get_workspace(service: TenantService = Depends(get_tenant_service)) -> TenantRead:
    return await service.get()


@router.patch(
    "/workspace",
    response_model=TenantRead,
    dependencies=[Depends(require(Permission.SETTINGS_MANAGE))],
)
async def update_workspace(
    body: TenantUpdate, service: TenantService = Depends(get_tenant_service)
) -> TenantRead:
    return await service.update(body)


@router.get(
    "/workspace/members",
    response_model=list[MemberRead],
    dependencies=[Depends(require(Permission.TENANT_READ))],
)
async def list_members(service: TenantService = Depends(get_tenant_service)) -> list[MemberRead]:
    return await service.members()


@router.patch(
    "/workspace/members/{membership_id}",
    response_model=MemberRead,
    dependencies=[Depends(sensitive_action_limit("members"))],
)
async def update_member(
    membership_id: uuid.UUID,
    body: MemberUpdate,
    current: CurrentUser = Depends(members_manager),
    service: TenantService = Depends(get_tenant_service),
) -> MemberRead:
    return await service.update_member(current, membership_id, body)

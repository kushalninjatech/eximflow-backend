"""The signed-in person, invitations, member removal, roles and approval limits (ADR 0077)."""

from __future__ import annotations

import uuid
from enum import Enum
from typing import Annotated

from fastapi import APIRouter, Depends, File, Header, Query, Request, Response, UploadFile, status

from app.api.deps import (
    get_access_service,
    get_idempotency_service,
    get_profile_service,
    require,
    require_any,
)
from app.api.ratelimits import sensitive_action_limit
from app.api.uploads import read_capped
from app.core.access_constants import InvitationStatus
from app.core.config import get_settings
from app.core.http import etag_for, parse_if_match
from app.core.permissions import Permission
from app.schemas.access import (
    ApprovalLimitsRead,
    ApprovalLimitsUpdate,
    InvitationCreate,
    InvitationRead,
    MeUpdate,
    ProfileRead,
    RoleRead,
    SignatureRead,
    WorkspaceSummary,
)
from app.schemas.auth import CurrentUser
from app.schemas.pagination import Page
from app.services.access_service import AccessService
from app.services.idempotency_service import IdempotencyService
from app.services.profile_service import ProfileService

router = APIRouter()
WS: list[str | Enum] = ["workspace"]

members_manager = require(Permission.MEMBERS_MANAGE)
MEMBER_WRITE = [Depends(members_manager), Depends(sensitive_action_limit("members"))]

# ---------------------------------------------------------------- me


@router.patch("/me", response_model=ProfileRead, summary="Update my profile", tags=WS)
async def update_me(
    body: MeUpdate, service: ProfileService = Depends(get_profile_service)
) -> ProfileRead:
    """Name, phone (E.164), time zone (IANA) and language (BCP 47)."""
    return await service.update(body)


@router.put("/me/signature", response_model=SignatureRead, summary="Upload my signature", tags=WS)
async def put_my_signature(
    file: Annotated[UploadFile, File(description="PNG or JPEG")],
    service: ProfileService = Depends(get_profile_service),
) -> SignatureRead:
    """Stored in this workspace; documents signed by you (as a signatory) print it."""
    data = await read_capped(file, get_settings().signature_max_bytes)
    return await service.put_signature(data)


@router.get(
    "/me/workspaces", response_model=list[WorkspaceSummary], summary="List my workspaces", tags=WS
)
async def list_my_workspaces(
    service: ProfileService = Depends(get_profile_service),
) -> list[WorkspaceSummary]:
    """Workspaces you can switch to (switch by activating `external_org_id` at sign-in)."""
    return await service.workspaces()


# ---------------------------------------------------------------- members and invitations


@router.delete(
    "/workspace/members/{membership_id}",
    status_code=status.HTTP_204_NO_CONTENT,
    dependencies=[Depends(sensitive_action_limit("members"))],
    summary="Remove a member",
    tags=WS,
)
async def remove_member(
    membership_id: uuid.UUID,
    current: CurrentUser = Depends(members_manager),
    service: AccessService = Depends(get_access_service),
) -> None:
    """Access ends at once; sign-in membership is removed through the outbox. Never the last
    owner, never yourself."""
    await service.remove_member(current, membership_id)


@router.get(
    "/workspace/invitations",
    response_model=Page[InvitationRead],
    dependencies=[Depends(members_manager)],
    summary="List invitations",
    tags=WS,
)
async def list_invitations(
    status_: Annotated[list[InvitationStatus] | None, Query(alias="status")] = None,
    cursor: str | None = None,
    limit: Annotated[int | None, Query(ge=1, le=200)] = None,
    service: AccessService = Depends(get_access_service),
) -> Page[InvitationRead]:
    return await service.list_invitations(statuses=status_, cursor=cursor, limit=limit)


@router.post(
    "/workspace/invitations",
    response_model=InvitationRead,
    status_code=status.HTTP_201_CREATED,
    dependencies=[Depends(sensitive_action_limit("members"))],
    summary="Invite someone",
    tags=WS,
)
async def create_invitation(
    body: InvitationCreate,
    request: Request,
    idempotency_key: Annotated[str | None, Header()] = None,
    current: CurrentUser = Depends(members_manager),
    service: AccessService = Depends(get_access_service),
    idempotency: IdempotencyService = Depends(get_idempotency_service),
) -> InvitationRead:
    """The sign-in provider emails the link (through the outbox); accepting it gives the invited
    role."""
    return await idempotency.run(
        idempotency_key,
        method="POST",
        path=request.url.path,
        body=body,
        status=status.HTTP_201_CREATED,
        call=lambda: service.invite(current, body),
        model=InvitationRead,
    )


@router.delete(
    "/workspace/invitations/{invitation_id}",
    response_model=InvitationRead,
    dependencies=MEMBER_WRITE,
    summary="Revoke an invitation",
    tags=WS,
)
async def revoke_invitation(
    invitation_id: uuid.UUID, service: AccessService = Depends(get_access_service)
) -> InvitationRead:
    return await service.revoke(invitation_id)


# ---------------------------------------------------------------- roles and approval limits


@router.get(
    "/roles",
    response_model=list[RoleRead],
    dependencies=[Depends(require(Permission.TENANT_READ))],
    tags=["settings"],
    summary="List roles and their permissions",
)
async def list_roles(service: AccessService = Depends(get_access_service)) -> list[RoleRead]:
    return await service.roles()


@router.get(
    "/settings/approval-limits",
    response_model=ApprovalLimitsRead,
    dependencies=[Depends(require_any(Permission.SETTINGS_MANAGE, Permission.FINANCE_READ))],
    tags=["settings"],
    summary="Get approval limits",
)
async def get_approval_limits(
    response: Response, service: AccessService = Depends(get_access_service)
) -> ApprovalLimitsRead:
    limits = await service.approval_limits()
    response.headers["ETag"] = etag_for(limits.version)
    return limits


@router.put(
    "/settings/approval-limits",
    response_model=ApprovalLimitsRead,
    # Money settings: owners only (settings:manage and finance:write together).
    dependencies=[
        Depends(require(Permission.SETTINGS_MANAGE)),
        Depends(require(Permission.FINANCE_WRITE)),
        Depends(sensitive_action_limit("approval_limits")),
    ],
    tags=["settings"],
    summary="Set approval limits",
)
async def set_approval_limits(
    body: ApprovalLimitsUpdate,
    response: Response,
    if_match: Annotated[str | None, Header()] = None,
    service: AccessService = Depends(get_access_service),
) -> ApprovalLimitsRead:
    """Limits by role (members without their own limit), the quotation margin floor and the
    payment threshold above which only an owner approves. Send `If-Match: W/"0"` the first
    time."""
    limits = await service.set_approval_limits(body, expected_version=parse_if_match(if_match))
    response.headers["ETag"] = etag_for(limits.version)
    return limits

"""Sign-up approval for platform operators (#713, ADR 0705): the switch, the list of self-service
sign-ups, approve and decline. Behind the router-level operator guard; writes need role
`operator`."""

from __future__ import annotations

import uuid
from typing import Annotated

from fastapi import APIRouter, Depends, Query

from app.api.deps import get_object_storage, get_queue, get_session_factory
from app.api.ops.deps import get_operator
from app.clients.queue.base import TaskQueue
from app.clients.storage.base import ObjectStorage
from app.core.config import get_settings
from app.core.platform_ops_constants import SIGNUP_LIST_DEFAULT, SIGNUP_LIST_MAX, SignupFilter
from app.core.tenancy import TenantContext
from app.db.session import DbSession, SessionMaker
from app.repositories.data_rights import DataRightsRepositories
from app.schemas.ops_signups import (
    OpsSignupRead,
    SignupApprovalSettingRead,
    SignupApprovalSettingWrite,
    SignupApprove,
    SignupDecline,
)
from app.schemas.platform_ops import Operator
from app.services.data_rights_service import DataRightsService, data_rights_settings
from app.services.signup_approval_service import SignupApprovalService

router = APIRouter()


def get_signup_approval_service(
    sessions: SessionMaker = Depends(get_session_factory),
    queue: TaskQueue = Depends(get_queue),
    storage: ObjectStorage = Depends(get_object_storage),
) -> SignupApprovalService:
    settings = get_settings()

    def data_rights(ctx: TenantContext, db: DbSession) -> DataRightsService:
        return DataRightsService(
            ctx, DataRightsRepositories.on(db), queue, storage, data_rights_settings(settings)
        )

    return SignupApprovalService(sessions, settings, data_rights)


Service = Annotated[SignupApprovalService, Depends(get_signup_approval_service)]
Op = Annotated[Operator, Depends(get_operator)]


@router.get(
    "/settings/signup-approval",
    response_model=SignupApprovalSettingRead,
    summary="Read whether new sign-ups need approval",
)
async def get_signup_approval(service: Service) -> SignupApprovalSettingRead:
    """Off until an operator turns it on."""
    return await service.get_setting()


@router.put(
    "/settings/signup-approval",
    response_model=SignupApprovalSettingRead,
    summary="Require approval for new sign-ups, or stop requiring it",
)
async def put_signup_approval(
    body: SignupApprovalSettingWrite, operator: Op, service: Service
) -> SignupApprovalSettingRead:
    """Affects workspaces created afterwards only; existing workspaces keep their state."""
    return await service.set_setting(operator, body.required)


@router.get(
    "/signups",
    response_model=list[OpsSignupRead],
    summary="List self-service sign-ups",
)
async def list_signups(
    service: Service,
    status: SignupFilter = SignupFilter.PENDING,
    limit: Annotated[int, Query(ge=1, le=SIGNUP_LIST_MAX)] = SIGNUP_LIST_DEFAULT,
) -> list[OpsSignupRead]:
    """Newest first. Workspaces EximFlow staff provisioned and the platform workspace are never
    listed."""
    return await service.list(status, limit=limit)


@router.post(
    "/signups/{tenant_id}/approve",
    response_model=OpsSignupRead,
    summary="Approve a pending sign-up",
)
async def approve_signup(
    tenant_id: uuid.UUID, body: SignupApprove, operator: Op, service: Service
) -> OpsSignupRead:
    """Lifts the hold, posts the first credit grant and emails the creator."""
    return await service.approve(operator, tenant_id, body.note)


@router.post(
    "/signups/{tenant_id}/decline",
    response_model=OpsSignupRead,
    summary="Decline a pending sign-up",
)
async def decline_signup(
    tenant_id: uuid.UUID, body: SignupDecline, operator: Op, service: Service
) -> OpsSignupRead:
    """Holds the workspace as declined, schedules its deletion and emails the creator."""
    return await service.decline(operator, tenant_id, body.reason)

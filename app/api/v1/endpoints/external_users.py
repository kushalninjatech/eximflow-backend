"""Outside people (ADR 0410): customs broker, forwarder, buyer and supplier contacts with access to
chosen records through the portal — thin.

Reading needs `members:manage` or `settings:manage`; writing `members:manage`. Rows answer with an
`ETag`; PATCH and DELETE require `If-Match`, resending the invitation checks it when sent; the
create accepts an `Idempotency-Key`. Inviting and resending send email, so they share the members
rate limit.
"""

from __future__ import annotations

import uuid
from enum import Enum
from typing import Annotated, Final

from fastapi import APIRouter, Depends, Header, Query, Request, Response, status

from app.api.deps import (
    get_external_user_service,
    get_idempotency_service,
    require,
    require_any,
)
from app.api.ratelimits import sensitive_action_limit
from app.api.screens import screens
from app.core.constants import ExternalUserKind, ExternalUserStatus
from app.core.http import etag_for, parse_if_match
from app.core.permissions import Permission
from app.schemas.external_user import ExternalUserCreate, ExternalUserRead, ExternalUserUpdate
from app.schemas.pagination import Page
from app.services.external_user_service import ExternalUserService
from app.services.idempotency_service import IdempotencyService

router = APIRouter(prefix="/workspace/external-users")
TAGS: list[str | Enum] = ["workspace"]
SCREENS = screens("POR-02", "POR-03", "POR-04", "POR-05", "POR-06")

READ = [Depends(require_any(Permission.MEMBERS_MANAGE, Permission.SETTINGS_MANAGE))]
WRITE = [Depends(require(Permission.MEMBERS_MANAGE))]
SENDS = [*WRITE, Depends(sensitive_action_limit("members"))]
Service = Annotated[ExternalUserService, Depends(get_external_user_service)]
IfMatch = Annotated[str | None, Header()]
ITEM = "/{external_user_id}"


@router.get(
    "",
    response_model=Page[ExternalUserRead],
    dependencies=READ,
    summary="Outside people with portal access, newest first",
    tags=TAGS,
    openapi_extra=SCREENS,
)
async def list_external_users(
    service: Service,
    q: Annotated[str | None, Query(max_length=100, description="Name, email or company")] = None,
    kind: ExternalUserKind | None = None,
    status_: Annotated[ExternalUserStatus | None, Query(alias="status")] = None,
    party_id: uuid.UUID | None = None,
    include_archived: Annotated[
        bool, Query(description="Also list archived outside people (workspace admins).")
    ] = False,
    cursor: str | None = None,
    limit: Annotated[int | None, Query(ge=1, le=200)] = None,
) -> Page[ExternalUserRead]:
    return await service.list(
        q=q,
        kind=kind,
        status=status_,
        party_id=party_id,
        include_archived=include_archived,
        cursor=cursor,
        limit=limit,
    )


@router.get(
    ITEM,
    response_model=ExternalUserRead,
    dependencies=READ,
    summary="An outside person with their company, access and invitation",
    tags=TAGS,
    openapi_extra=SCREENS,
)
async def get_external_user(
    external_user_id: uuid.UUID, response: Response, service: Service
) -> ExternalUserRead:
    result = await service.get(external_user_id)
    response.headers["ETag"] = etag_for(result.version)
    return result


@router.post(
    "",
    response_model=ExternalUserRead,
    status_code=status.HTTP_201_CREATED,
    dependencies=SENDS,
    summary="Invite an outside person to the portal with access to chosen records",
    tags=TAGS,
    openapi_extra=SCREENS,
)
async def create_external_user(
    body: ExternalUserCreate,
    request: Request,
    response: Response,
    service: Service,
    idempotency: IdempotencyService = Depends(get_idempotency_service),
    idempotency_key: Annotated[str | None, Header()] = None,
) -> ExternalUserRead:
    """Sends the portal invitation by email (through the outbox): your click is the approval. They
    never become a member of the workspace."""
    result = await idempotency.run(
        idempotency_key,
        method="POST",
        path=request.url.path,
        body=body,
        status=status.HTTP_201_CREATED,
        call=lambda: service.create(body),
        model=ExternalUserRead,
    )
    response.headers["ETag"] = etag_for(result.version)
    return result


@router.patch(
    ITEM,
    response_model=ExternalUserRead,
    dependencies=WRITE,
    summary="Change an outside person's name, language or access, or suspend them",
    tags=TAGS,
    openapi_extra=SCREENS,
)
async def update_external_user(
    external_user_id: uuid.UUID,
    body: ExternalUserUpdate,
    response: Response,
    service: Service,
    if_match: IfMatch = None,
) -> ExternalUserRead:
    """A new `access` replaces the whole set of records at once."""
    result = await service.update(external_user_id, body, expected_version=parse_if_match(if_match))
    response.headers["ETag"] = etag_for(result.version)
    return result


@router.delete(
    ITEM,
    status_code=status.HTTP_204_NO_CONTENT,
    dependencies=WRITE,
    summary="Remove an outside person's portal access (archived, history kept)",
    tags=TAGS,
    openapi_extra=SCREENS,
)
async def archive_external_user(
    external_user_id: uuid.UUID, service: Service, if_match: IfMatch = None
) -> None:
    """Access ends at once and a pending invitation is withdrawn."""
    await service.archive(external_user_id, expected_version=parse_if_match(if_match))


@router.post(
    f"{ITEM}/resend-invite",
    response_model=ExternalUserRead,
    status_code=status.HTTP_202_ACCEPTED,
    dependencies=SENDS,
    summary="Send the portal invitation again to someone who hasn't signed in yet",
    tags=TAGS,
    # No x-screens: API_PLAN has no row for this route yet (the plan is the orchestrator's), and
    # the coverage check refuses screens the plan doesn't map.
)
async def resend_external_user_invite(
    external_user_id: uuid.UUID, response: Response, service: Service, if_match: IfMatch = None
) -> ExternalUserRead:
    result = await service.resend_invite(
        external_user_id,
        expected_version=parse_if_match(if_match) if if_match is not None else None,
    )
    response.headers["ETag"] = etag_for(result.version)
    return result


# Where app/api/v1/router.py includes this module's routers (#799).
ROUTER_ORDER: Final[int] = 1310

"""Custom roles and field-level hiding (SET-07, ADR 0145). Fixed roles are listed by
`GET /roles` in `access.py`, which includes the custom ones."""

from __future__ import annotations

import uuid
from typing import Annotated, Final

from fastapi import APIRouter, Depends, Header, Response, status

from app.api.deps import get_custom_role_service, require
from app.api.ratelimits import sensitive_action_limit
from app.api.screens import screens
from app.core.http import etag_for, parse_if_match
from app.core.permissions import Permission
from app.schemas.access import RoleRead
from app.schemas.auth import CurrentUser
from app.schemas.platform_access import AccessCatalogueRead, CustomRoleCreate, CustomRoleUpdate
from app.services.custom_role_service import CustomRoleService, catalogue

router = APIRouter(tags=["settings"])
ROLES = screens("SET-07")
manager = require(Permission.MEMBERS_MANAGE)
LIMIT = [Depends(sensitive_action_limit("roles"))]


@router.get(
    "/permissions",
    response_model=AccessCatalogueRead,
    dependencies=[Depends(require(Permission.TENANT_READ))],
    summary="List permissions and the fields a role can hide",
    openapi_extra=ROLES,
)
async def get_access_catalogue() -> AccessCatalogueRead:
    """What the role editor offers: every permission (owner-only ones aren't assignable), the
    field classes that can be hidden (cost, margin, supplier, bank) and the resources each
    applies to."""
    return catalogue()


@router.get(
    "/roles/{role_id}",
    response_model=RoleRead,
    dependencies=[Depends(require(Permission.TENANT_READ))],
    summary="Get a custom role",
    openapi_extra=ROLES,
)
async def get_custom_role(
    role_id: uuid.UUID,
    response: Response,
    service: CustomRoleService = Depends(get_custom_role_service),
) -> RoleRead:
    role = await service.get(role_id)
    response.headers["ETag"] = etag_for(role.version or 0)
    return role


@router.post(
    "/roles",
    response_model=RoleRead,
    status_code=status.HTTP_201_CREATED,
    dependencies=LIMIT,
    summary="Create a custom role",
    openapi_extra=ROLES,
)
async def create_custom_role(
    body: CustomRoleCreate,
    response: Response,
    current: CurrentUser = Depends(manager),
    service: CustomRoleService = Depends(get_custom_role_service),
) -> RoleRead:
    """A named set of permissions plus fields to hide (by class, everywhere or per resource).
    You can't create a role that can do or see more than you."""
    role = await service.create(current, body)
    response.headers["ETag"] = etag_for(role.version or 1)
    return role


@router.patch(
    "/roles/{role_id}",
    response_model=RoleRead,
    dependencies=LIMIT,
    summary="Change a custom role",
    openapi_extra=ROLES,
)
async def update_custom_role(
    role_id: uuid.UUID,
    body: CustomRoleUpdate,
    response: Response,
    if_match: Annotated[str | None, Header()] = None,
    current: CurrentUser = Depends(manager),
    service: CustomRoleService = Depends(get_custom_role_service),
) -> RoleRead:
    """Applies to every member with the role at their next request."""
    role = await service.update(current, role_id, body, expected_version=parse_if_match(if_match))
    response.headers["ETag"] = etag_for(role.version or 0)
    return role


@router.delete(
    "/roles/{role_id}",
    response_model=RoleRead,
    dependencies=LIMIT,
    summary="Archive a custom role",
    openapi_extra=ROLES,
)
async def archive_custom_role(
    role_id: uuid.UUID,
    current: CurrentUser = Depends(manager),
    service: CustomRoleService = Depends(get_custom_role_service),
) -> RoleRead:
    """409 while members or webhook subscriptions use it."""
    return await service.archive(current, role_id)


# Where app/api/v1/router.py includes this module's routers (#799).
ROUTER_ORDER: Final[int] = 50

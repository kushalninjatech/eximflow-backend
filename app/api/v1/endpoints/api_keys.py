"""Workspace API keys (SET-19, ADR 0146). Managing keys is never possible with a key: these routes
are outside the public API, so a key calling them gets 403."""

from __future__ import annotations

import uuid
from typing import Annotated, Final

from fastapi import APIRouter, Depends, Header, Query, Response, status

from app.api.deps import get_api_key_service, require
from app.api.ratelimits import sensitive_action_limit
from app.api.screens import screens
from app.core.http import etag_for, parse_if_match
from app.core.permissions import Permission
from app.schemas.auth import CurrentUser
from app.schemas.pagination import Page
from app.schemas.platform_access import (
    ApiKeyCreate,
    ApiKeyRead,
    ApiKeyRequestRead,
    ApiKeyRotate,
    ApiKeySecret,
    ApiKeyUpdate,
    ApiScopeRead,
)
from app.services.api_key_service import ApiKeyService, scopes_catalogue

router = APIRouter(tags=["api-keys"])
KEYS = screens("SET-19")
manager = require(Permission.INTEGRATIONS_MANAGE)
READ = [Depends(manager)]
WRITE = [Depends(sensitive_action_limit("api_keys"))]


@router.get(
    "/api-scopes",
    response_model=list[ApiScopeRead],
    dependencies=[Depends(require(Permission.TENANT_READ))],
    summary="List API key scopes",
    openapi_extra=KEYS,
)
async def list_api_scopes() -> list[ApiScopeRead]:
    """Each scope, what it allows and the public operations it opens."""
    return scopes_catalogue()


@router.get(
    "/api-keys",
    response_model=Page[ApiKeyRead],
    dependencies=READ,
    summary="List API keys",
    openapi_extra=KEYS,
)
async def list_api_keys(
    include_revoked: bool = False,
    member_id: uuid.UUID | None = None,
    cursor: str | None = None,
    limit: Annotated[int | None, Query(ge=1, le=200)] = None,
    service: ApiKeyService = Depends(get_api_key_service),
) -> Page[ApiKeyRead]:
    return await service.list(
        include_revoked=include_revoked, member_id=member_id, cursor=cursor, limit=limit
    )


@router.post(
    "/api-keys",
    response_model=ApiKeySecret,
    status_code=status.HTTP_201_CREATED,
    dependencies=WRITE,
    summary="Create an API key",
    openapi_extra=KEYS,
)
async def create_api_key(
    body: ApiKeyCreate,
    response: Response,
    current: CurrentUser = Depends(manager),
    service: ApiKeyService = Depends(get_api_key_service),
) -> ApiKeySecret:
    """`token` is shown this once and never stored; keep it in your secret manager. The key acts
    for `member_id` (default: you), limited to its scopes. No `Idempotency-Key`: a replay would
    have to store the token."""
    key = await service.create(current, body)
    response.headers["ETag"] = etag_for(key.version)
    response.headers["Cache-Control"] = "no-store"
    return key


@router.get(
    "/api-keys/{api_key_id}",
    response_model=ApiKeyRead,
    dependencies=READ,
    summary="Get an API key",
    openapi_extra=KEYS,
)
async def get_api_key(
    api_key_id: uuid.UUID,
    response: Response,
    service: ApiKeyService = Depends(get_api_key_service),
) -> ApiKeyRead:
    key = await service.get(api_key_id)
    response.headers["ETag"] = etag_for(key.version)
    return key


@router.patch(
    "/api-keys/{api_key_id}",
    response_model=ApiKeyRead,
    dependencies=WRITE,
    summary="Change an API key",
    openapi_extra=KEYS,
)
async def update_api_key(
    api_key_id: uuid.UUID,
    body: ApiKeyUpdate,
    response: Response,
    if_match: Annotated[str | None, Header()] = None,
    current: CurrentUser = Depends(manager),
    service: ApiKeyService = Depends(get_api_key_service),
) -> ApiKeyRead:
    """Name, scopes, IP allow-list and rate limit; applies from the key's next request."""
    key = await service.update(current, api_key_id, body, expected_version=parse_if_match(if_match))
    response.headers["ETag"] = etag_for(key.version)
    return key


@router.post(
    "/api-keys/{api_key_id}/rotate",
    response_model=ApiKeySecret,
    status_code=status.HTTP_201_CREATED,
    dependencies=WRITE,
    summary="Rotate an API key",
    openapi_extra=KEYS,
)
async def rotate_api_key(
    api_key_id: uuid.UUID,
    body: ApiKeyRotate,
    response: Response,
    current: CurrentUser = Depends(manager),
    service: ApiKeyService = Depends(get_api_key_service),
) -> ApiKeySecret:
    """A new key (token shown once) replaces this one; the old key keeps working for
    `overlap_hours` so integrations can switch without downtime."""
    key = await service.rotate(current, api_key_id, body)
    response.headers["Cache-Control"] = "no-store"
    return key


@router.post(
    "/api-keys/{api_key_id}/revoke",
    response_model=ApiKeyRead,
    dependencies=[*WRITE, Depends(manager)],
    summary="Revoke an API key",
    openapi_extra=KEYS,
)
async def revoke_api_key(
    api_key_id: uuid.UUID, service: ApiKeyService = Depends(get_api_key_service)
) -> ApiKeyRead:
    """Immediate and final."""
    return await service.revoke(api_key_id)


@router.get(
    "/api-keys/{api_key_id}/requests",
    response_model=Page[ApiKeyRequestRead],
    dependencies=READ,
    summary="List the requests made with an API key",
    openapi_extra=KEYS,
)
async def list_api_key_requests(
    api_key_id: uuid.UUID,
    cursor: str | None = None,
    limit: Annotated[int | None, Query(ge=1, le=200)] = None,
    service: ApiKeyService = Depends(get_api_key_service),
) -> Page[ApiKeyRequestRead]:
    """The audit of the key's use, newest first: allowed and refused requests alike."""
    return await service.requests(api_key_id, cursor=cursor, limit=limit)


# Where app/api/v1/router.py includes this module's routers (#799).
ROUTER_ORDER: Final[int] = 60

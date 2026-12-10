"""The workspace's own units, package types and places (SET-10; ADR 0255). Thin: the service
decides. Writes take `If-Match`; creates accept an `Idempotency-Key`; `DELETE` archives."""

from __future__ import annotations

import uuid
from typing import Annotated, Final

from fastapi import APIRouter, Depends, Header, Query, Request, Response, status

from app.api.deps import get_idempotency_service, get_master_list_service, require
from app.api.screens import screens
from app.core.http import etag_for, parse_if_match
from app.core.master_list_constants import ENTRY_KIND_OF, MasterListKind
from app.core.permissions import Permission
from app.schemas.master_list import MasterEntryCreate, MasterEntryRead, MasterEntryUpdate
from app.schemas.pagination import Page
from app.services.idempotency_service import IdempotencyService
from app.services.master_list_service import MasterListService

router = APIRouter(prefix="/master-lists", tags=["settings"])

READ = [Depends(require(Permission.TRADE_READ))]
WRITE = [Depends(require(Permission.SETTINGS_MANAGE))]
SCREENS = screens("SET-10")


@router.get(
    "/{kind}",
    response_model=Page[MasterEntryRead],
    dependencies=READ,
    summary="List the workspace's own units, package types or places",
    openapi_extra=SCREENS,
    operation_id="list_master_entries",
)
async def list_master_entries(
    kind: MasterListKind,
    include_archived: Annotated[
        bool, Query(description="Also list archived entries (workspace admins).")
    ] = False,
    cursor: str | None = None,
    limit: Annotated[int | None, Query(ge=1, le=200)] = None,
    service: MasterListService = Depends(get_master_list_service),
) -> Page[MasterEntryRead]:
    return await service.list(
        ENTRY_KIND_OF[kind], include_archived=include_archived, cursor=cursor, limit=limit
    )


@router.post(
    "/{kind}",
    response_model=MasterEntryRead,
    status_code=status.HTTP_201_CREATED,
    dependencies=WRITE,
    summary="Add an entry of your own",
    openapi_extra=SCREENS,
    operation_id="create_master_entry",
)
async def create_master_entry(
    kind: MasterListKind,
    body: MasterEntryCreate,
    request: Request,
    response: Response,
    idempotency_key: Annotated[str | None, Header()] = None,
    service: MasterListService = Depends(get_master_list_service),
    idempotency: IdempotencyService = Depends(get_idempotency_service),
) -> MasterEntryRead:
    entry = await idempotency.run(
        idempotency_key,
        method="POST",
        path=request.url.path,
        body=body,
        status=status.HTTP_201_CREATED,
        call=lambda: service.create(ENTRY_KIND_OF[kind], body),
        model=MasterEntryRead,
    )
    response.headers["ETag"] = etag_for(entry.version)
    return entry


@router.patch(
    "/{kind}/{entry_id}",
    response_model=MasterEntryRead,
    dependencies=WRITE,
    summary="Edit an entry",
    openapi_extra=SCREENS,
    operation_id="update_master_entry",
)
async def update_master_entry(
    kind: MasterListKind,
    entry_id: uuid.UUID,
    body: MasterEntryUpdate,
    response: Response,
    if_match: Annotated[str | None, Header()] = None,
    service: MasterListService = Depends(get_master_list_service),
) -> MasterEntryRead:
    entry = await service.update(
        ENTRY_KIND_OF[kind], entry_id, body, expected_version=parse_if_match(if_match)
    )
    response.headers["ETag"] = etag_for(entry.version)
    return entry


@router.delete(
    "/{kind}/{entry_id}",
    status_code=status.HTTP_204_NO_CONTENT,
    dependencies=WRITE,
    summary="Archive an entry",
    openapi_extra=SCREENS,
    operation_id="archive_master_entry",
)
async def archive_master_entry(
    kind: MasterListKind,
    entry_id: uuid.UUID,
    if_match: Annotated[str | None, Header()] = None,
    service: MasterListService = Depends(get_master_list_service),
) -> None:
    await service.archive(ENTRY_KIND_OF[kind], entry_id, expected_version=parse_if_match(if_match))


@router.post(
    "/{kind}/{entry_id}/restore",
    response_model=MasterEntryRead,
    dependencies=WRITE,
    summary="Restore an archived entry",
    openapi_extra=SCREENS,
    operation_id="restore_master_entry",
)
async def restore_master_entry(
    kind: MasterListKind,
    entry_id: uuid.UUID,
    response: Response,
    service: MasterListService = Depends(get_master_list_service),
) -> MasterEntryRead:
    entry = await service.restore(ENTRY_KIND_OF[kind], entry_id)
    response.headers["ETag"] = etag_for(entry.version)
    return entry


# Where app/api/v1/router.py includes this module's routers (#799).
ROUTER_ORDER: Final[int] = 1090

"""Playbooks: reusable task templates with relative due dates (TSK-03, ADR 0390) — thin."""

from __future__ import annotations

import uuid
from typing import Annotated, Final

from fastapi import APIRouter, Depends, Header, Query, Request, Response, status

from app.api.deps import get_idempotency_service, get_playbook_service, require
from app.api.deps.playbook_apply import get_playbook_apply_service
from app.api.screens import screens
from app.core.http import etag_for, parse_if_match
from app.core.permissions import Permission
from app.schemas.pagination import Page
from app.schemas.playbook_apply import PlaybookApplyResult
from app.schemas.playbooks import PlaybookCreate, PlaybookRead, PlaybookUpdate
from app.services.idempotency_service import IdempotencyService
from app.services.playbook_apply_service import PlaybookApplyService
from app.services.playbook_service import PlaybookService

router = APIRouter(prefix="/playbooks", tags=["playbooks"])

READ = [Depends(require(Permission.TRADE_READ))]
WRITE = [Depends(require(Permission.SETTINGS_MANAGE))]
Service = Annotated[PlaybookService, Depends(get_playbook_service)]


@router.get(
    "",
    response_model=Page[PlaybookRead],
    dependencies=READ,
    summary="Playbooks, by name",
    operation_id="list_playbooks",
    openapi_extra=screens("TSK-03", "TSK-04"),
)
async def list_playbooks(
    service: Service,
    include_archived: Annotated[
        bool, Query(description="Also list archived playbooks (workspace admins).")
    ] = False,
    cursor: str | None = None,
    limit: Annotated[int | None, Query(ge=1, le=200)] = None,
) -> Page[PlaybookRead]:
    return await service.list(include_archived=include_archived, cursor=cursor, limit=limit)


@router.post(
    "",
    response_model=PlaybookRead,
    status_code=status.HTTP_201_CREATED,
    dependencies=WRITE,
    summary="Create a playbook",
    operation_id="create_playbook",
    openapi_extra=screens("TSK-03", "TSK-04"),
)
async def create_playbook(
    body: PlaybookCreate,
    request: Request,
    response: Response,
    service: Service,
    idempotency: Annotated[IdempotencyService, Depends(get_idempotency_service)],
    idempotency_key: Annotated[str | None, Header()] = None,
) -> PlaybookRead:
    playbook = await idempotency.run(
        idempotency_key,
        method="POST",
        path=request.url.path,
        body=body,
        status=status.HTTP_201_CREATED,
        call=lambda: service.create(body),
        model=PlaybookRead,
    )
    response.headers["ETag"] = etag_for(playbook.version)
    return playbook


@router.get(
    "/{playbook_id}",
    response_model=PlaybookRead,
    dependencies=READ,
    summary="A playbook with its steps",
    operation_id="get_playbook",
    openapi_extra=screens("TSK-03", "TSK-04"),
)
async def get_playbook(
    playbook_id: uuid.UUID, response: Response, service: Service
) -> PlaybookRead:
    playbook = await service.get(playbook_id)
    response.headers["ETag"] = etag_for(playbook.version)
    return playbook


@router.patch(
    "/{playbook_id}",
    response_model=PlaybookRead,
    dependencies=WRITE,
    summary="Change a playbook (steps replace the list; ids are kept when sent)",
    operation_id="update_playbook",
    openapi_extra=screens("TSK-03", "TSK-04"),
)
async def update_playbook(
    playbook_id: uuid.UUID,
    body: PlaybookUpdate,
    response: Response,
    service: Service,
    if_match: Annotated[str | None, Header()] = None,
) -> PlaybookRead:
    playbook = await service.update(playbook_id, body, expected_version=parse_if_match(if_match))
    response.headers["ETag"] = etag_for(playbook.version)
    return playbook


@router.delete(
    "/{playbook_id}",
    status_code=status.HTTP_204_NO_CONTENT,
    dependencies=WRITE,
    summary="Archive a playbook",
    operation_id="archive_playbook",
    openapi_extra=screens("TSK-03", "TSK-04"),
)
async def archive_playbook(
    playbook_id: uuid.UUID,
    service: Service,
    if_match: Annotated[str | None, Header()] = None,
) -> None:
    await service.archive(playbook_id, expected_version=parse_if_match(if_match))


# --- #195 apply playbook
apply_router = APIRouter(prefix="/shipments", tags=["playbooks"])


@apply_router.post(
    "/{shipment_id}/playbooks/{playbook_id}/apply",
    response_model=PlaybookApplyResult,
    dependencies=[Depends(require(Permission.TRADE_WRITE))],
    summary="Apply a playbook: its steps become tasks on this shipment",
    operation_id="apply_playbook",
    openapi_extra=screens("TSK-03", "TSK-04"),
)
async def apply_playbook(
    shipment_id: uuid.UUID,
    playbook_id: uuid.UUID,
    request: Request,
    service: Annotated[PlaybookApplyService, Depends(get_playbook_apply_service)],
    idempotency: Annotated[IdempotencyService, Depends(get_idempotency_service)],
    idempotency_key: Annotated[str | None, Header()] = None,
) -> PlaybookApplyResult:
    return await idempotency.run(
        idempotency_key,
        method="POST",
        path=request.url.path,
        body=None,
        status=status.HTTP_200_OK,
        call=lambda: service.apply(shipment_id, playbook_id),
        model=PlaybookApplyResult,
    )


# --- end #195
EXTRA_ROUTERS: Final[tuple[tuple[int, APIRouter], ...]] = ((1171, apply_router),)

# Where app/api/v1/router.py includes this module's routers (#799).
ROUTER_ORDER: Final[int] = 1170

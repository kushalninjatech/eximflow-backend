"""Share links (SHP-21, ADR 0391): read-only, expiring links to a shipment for outside people —
thin. Reads need `trade:read`, creating and revoking `trade:write`."""

from __future__ import annotations

import uuid
from typing import Annotated, Final

from fastapi import APIRouter, Depends, Header, Query, Request, status

from app.api.deps import get_idempotency_service, get_share_link_service, require
from app.api.screens import screens
from app.core.permissions import Permission
from app.core.share_tokens import ShareLinkStatus
from app.schemas.pagination import Page
from app.schemas.share_links import ShareLinkCreate, ShareLinkCreated, ShareLinkRead
from app.services.idempotency_service import IdempotencyService
from app.services.share_link_service import ShareLinkService

router = APIRouter(prefix="/share-links", tags=["share-links"])

READ = [Depends(require(Permission.TRADE_READ))]
WRITE = [Depends(require(Permission.TRADE_WRITE))]
# The API plan's row maps the writes to the share dialog and the public page it feeds (SHP-21,
# POR-01). The plan has no row for the two reads yet, so they carry no `x-screens` (the plan and
# `x-screens` must agree, `scripts/api_coverage.py`); they are tagged `share-links`.
SCREENS = screens("SHP-21", "POR-01")
ShareLinkSvc = Annotated[ShareLinkService, Depends(get_share_link_service)]


@router.post(
    "",
    response_model=ShareLinkCreated,
    status_code=status.HTTP_201_CREATED,
    dependencies=WRITE,
    summary="Create a share link (the token and URL are returned only here)",
    openapi_extra=SCREENS,
)
async def create_share_link(
    body: ShareLinkCreate,
    request: Request,
    service: ShareLinkSvc,
    idempotency_key: Annotated[str | None, Header()] = None,
    idempotency: IdempotencyService = Depends(get_idempotency_service),
) -> ShareLinkCreated:
    """Expiry is required and at most 90 days ahead. Sharing commercial values needs a role that
    sees them; sharing them or allowing downloads needs `approvals:decide`. A retry with the same
    `Idempotency-Key` creates nothing and answers 409 `share_token_shown_once`."""
    return await idempotency.run(
        idempotency_key,
        method="POST",
        path=request.url.path,
        body=body,
        status=status.HTTP_201_CREATED,
        call=lambda: service.create(body),
        model=ShareLinkCreated,
        reload=service.replay,
    )


@router.get(
    "",
    response_model=Page[ShareLinkRead],
    dependencies=READ,
    summary="Share links, newest first",
)
async def list_share_links(
    service: ShareLinkSvc,
    shipment_id: uuid.UUID | None = None,
    status: ShareLinkStatus | None = None,
    cursor: str | None = None,
    limit: Annotated[int | None, Query(ge=1, le=200)] = None,
) -> Page[ShareLinkRead]:
    """Never carries a token or URL."""
    return await service.list(shipment_id=shipment_id, status=status, cursor=cursor, limit=limit)


@router.get(
    "/{share_link_id}",
    response_model=ShareLinkRead,
    dependencies=READ,
    summary="A share link",
)
async def get_share_link(share_link_id: uuid.UUID, service: ShareLinkSvc) -> ShareLinkRead:
    """Never carries the token or URL."""
    return await service.get(share_link_id)


@router.delete(
    "/{share_link_id}",
    status_code=status.HTTP_204_NO_CONTENT,
    dependencies=WRITE,
    summary="Revoke a share link (immediate and permanent)",
    openapi_extra=SCREENS,
)
async def revoke_share_link(share_link_id: uuid.UUID, service: ShareLinkSvc) -> None:
    """Revoking a link already revoked changes nothing and answers 204 again."""
    await service.revoke(share_link_id)


# Where app/api/v1/router.py includes this module's routers (#799).
ROUTER_ORDER: Final[int] = 1260

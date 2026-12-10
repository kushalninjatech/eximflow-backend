"""Merge duplicate parties (PTY-09; ADR 0131). Thin: the service decides.

Owners and admins (`master:write` + `records:archived`), not limited to entities.
"""

from __future__ import annotations

import uuid
from typing import Annotated, Final

from fastapi import APIRouter, Depends, Header, Query, Request, status

from app.api.deps import get_idempotency_service, get_party_merge_service, require
from app.api.screens import screens
from app.core.masters_constants import MergeFieldChoice
from app.core.permissions import Permission
from app.schemas.party_merge import MergePreview, MergeRequest, MergeResult
from app.services.idempotency_service import IdempotencyService
from app.services.party_merge_service import PartyMergeService

router = APIRouter(prefix="/parties", tags=["parties"])

WRITE = [Depends(require(Permission.MASTER_WRITE))]
SCREENS = screens("PTY-09")


@router.get(
    "/{party_id}/merge-preview",
    response_model=MergePreview,
    dependencies=WRITE,
    summary="What merging this party into another would do",
    openapi_extra=SCREENS,
)
async def preview_party_merge(
    party_id: uuid.UUID,
    into_party_id: uuid.UUID,
    take_from_duplicate: Annotated[
        list[str] | None,
        Query(description="Profile fields to take from this party instead of the survivor."),
    ] = None,
    service: PartyMergeService = Depends(get_party_merge_service),
) -> MergePreview:
    """`party_id` is the duplicate; it is archived and points at `into_party_id`, the
    survivor, which gets every record."""
    fields = {f: MergeFieldChoice.SOURCE for f in take_from_duplicate or []}
    return await service.preview(party_id, into_party_id, fields=fields)


@router.post(
    "/{party_id}/merge",
    response_model=MergeResult,
    status_code=status.HTTP_200_OK,
    dependencies=WRITE,
    summary="Merge this duplicate party into another",
    openapi_extra=SCREENS,
)
async def merge_party(
    party_id: uuid.UUID,
    body: MergeRequest,
    request: Request,
    idempotency_key: Annotated[str | None, Header()] = None,
    service: PartyMergeService = Depends(get_party_merge_service),
    idempotency: IdempotencyService = Depends(get_idempotency_service),
) -> MergeResult:
    """Every reference moves to the survivor in one transaction; the duplicate keeps a
    redirect. Verified bank accounts move only with `reverify_bank_accounts: true` (409
    `bank_reverification_required` otherwise). There is no un-merge."""
    return await idempotency.run(
        idempotency_key,
        method="POST",
        path=request.url.path,
        body=body,
        status=status.HTTP_200_OK,
        call=lambda: service.merge(party_id, body),
        model=MergeResult,
    )


# Where app/api/v1/router.py includes this module's routers (#799).
ROUTER_ORDER: Final[int] = 140

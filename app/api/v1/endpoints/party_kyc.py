"""KYC files of parties with expiry (PTY-03i, PTY-13; ADR 0131). Thin: the service decides.

Reads need `master:read`, writes `master:write`; writes take `If-Match`, creates an
`Idempotency-Key`; `DELETE` archives (its reminders stop).
"""

from __future__ import annotations

import uuid
from typing import Annotated, Final

from fastapi import APIRouter, Depends, Header, Query, Request, Response, status

from app.api.deps import get_idempotency_service, get_party_kyc_service, require
from app.api.screens import screens
from app.core.http import etag_for, parse_if_match
from app.core.masters_constants import KycStatus
from app.core.permissions import Permission
from app.schemas.pagination import Page
from app.schemas.party_kyc import (
    KycDocumentCreate,
    KycDocumentRead,
    KycDocumentUpdate,
    PartyKycRead,
)
from app.services.idempotency_service import IdempotencyService
from app.services.party_kyc_service import PartyKycService

router = APIRouter(tags=["parties"])

READ = [Depends(require(Permission.MASTER_READ))]
WRITE = [Depends(require(Permission.MASTER_WRITE))]
SCREENS = screens("PTY-03i", "PTY-13")
FILES = "/parties/{party_id}/kyc-documents"


@router.get(
    FILES,
    response_model=PartyKycRead,
    dependencies=READ,
    summary="A party's KYC files and KYC status",
    openapi_extra=SCREENS,
)
async def list_party_kyc_documents(
    party_id: uuid.UUID,
    include_archived: Annotated[
        bool, Query(description="Also list archived files (workspace admins).")
    ] = False,
    service: PartyKycService = Depends(get_party_kyc_service),
) -> PartyKycRead:
    return await service.for_party(party_id, include_archived=include_archived)


@router.post(
    FILES,
    response_model=KycDocumentRead,
    status_code=status.HTTP_201_CREATED,
    dependencies=WRITE,
    summary="Add a KYC file to a party",
    openapi_extra=SCREENS,
)
async def create_party_kyc_document(
    party_id: uuid.UUID,
    body: KycDocumentCreate,
    request: Request,
    response: Response,
    idempotency_key: Annotated[str | None, Header()] = None,
    service: PartyKycService = Depends(get_party_kyc_service),
    idempotency: IdempotencyService = Depends(get_idempotency_service),
) -> KycDocumentRead:
    """Upload the file to the party first (`POST /files`), then name it here with its type and
    dates; reminders run 60, 30, 7 and 0 days before it expires."""
    row = await idempotency.run(
        idempotency_key,
        method="POST",
        path=request.url.path,
        body=body,
        status=status.HTTP_201_CREATED,
        call=lambda: service.create(party_id, body),
        model=KycDocumentRead,
    )
    response.headers["ETag"] = etag_for(row.version)
    return row


@router.get(
    FILES + "/{kyc_document_id}",
    response_model=KycDocumentRead,
    dependencies=READ,
    summary="Get a KYC file",
    openapi_extra=SCREENS,
)
async def get_party_kyc_document(
    party_id: uuid.UUID,
    kyc_document_id: uuid.UUID,
    response: Response,
    service: PartyKycService = Depends(get_party_kyc_service),
) -> KycDocumentRead:
    row = await service.get(party_id, kyc_document_id)
    response.headers["ETag"] = etag_for(row.version)
    return row


@router.patch(
    FILES + "/{kyc_document_id}",
    response_model=KycDocumentRead,
    dependencies=WRITE,
    summary="Edit a KYC file (a new expiry date re-schedules its reminders)",
    openapi_extra=SCREENS,
)
async def update_party_kyc_document(
    party_id: uuid.UUID,
    kyc_document_id: uuid.UUID,
    body: KycDocumentUpdate,
    response: Response,
    if_match: Annotated[str | None, Header()] = None,
    service: PartyKycService = Depends(get_party_kyc_service),
) -> KycDocumentRead:
    row = await service.update(
        party_id, kyc_document_id, body, expected_version=parse_if_match(if_match)
    )
    response.headers["ETag"] = etag_for(row.version)
    return row


@router.delete(
    FILES + "/{kyc_document_id}",
    status_code=status.HTTP_204_NO_CONTENT,
    dependencies=WRITE,
    summary="Archive a KYC file",
    openapi_extra=SCREENS,
)
async def delete_party_kyc_document(
    party_id: uuid.UUID,
    kyc_document_id: uuid.UUID,
    if_match: Annotated[str | None, Header()] = None,
    service: PartyKycService = Depends(get_party_kyc_service),
) -> None:
    await service.archive(party_id, kyc_document_id, expected_version=parse_if_match(if_match))


@router.get(
    "/kyc-documents",
    response_model=Page[KycDocumentRead],
    dependencies=READ,
    summary="KYC files across parties, soonest expiry first",
    openapi_extra=SCREENS,
)
async def list_kyc_documents(
    status: KycStatus | None = None,
    party_id: uuid.UUID | None = None,
    cursor: str | None = None,
    limit: Annotated[int | None, Query(ge=1, le=200)] = None,
    service: PartyKycService = Depends(get_party_kyc_service),
) -> Page[KycDocumentRead]:
    """`status=expiring`: expiring within 30 days or already expired; `status=expired`: past
    their expiry date."""
    return await service.list(status=status, party_id=party_id, cursor=cursor, limit=limit)


# Where app/api/v1/router.py includes this module's routers (#799).
ROUTER_ORDER: Final[int] = 130

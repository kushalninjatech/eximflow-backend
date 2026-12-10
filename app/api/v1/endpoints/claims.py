"""Claims register (ADR 0378, CLM-01/02) — thin.

A claim is a record: nothing is sent from here. Reads need `trade:read`, writes `trade:write`;
received-claim amounts follow the margin rule (`amounts_visible`).
"""

from __future__ import annotations

import uuid
from typing import Annotated, Final

from fastapi import (
    APIRouter,
    Depends,
    File,
    Form,
    Header,
    Query,
    Request,
    Response,
    UploadFile,
    status,
)
from fastapi.exceptions import RequestValidationError
from pydantic import ValidationError

from app.api.deps import get_claim_service, get_idempotency_service, require
from app.api.screens import screens
from app.api.uploads import read_capped
from app.core.claim_constants import (
    ClaimDirection,
    ClaimEvidenceKind,
    ClaimGroupBy,
    ClaimKind,
    ClaimStatus,
)
from app.core.config import get_settings
from app.core.http import etag_for, parse_if_match
from app.core.permissions import Permission
from app.schemas.claim import (
    ClaimBoard,
    ClaimCreate,
    ClaimDetail,
    ClaimEvidenceInput,
    ClaimEvidenceRead,
    ClaimFilter,
    ClaimRead,
    ClaimTransition,
    ClaimUpdate,
)
from app.schemas.document import UploadedFile
from app.schemas.pagination import Page
from app.services.claim_service import ClaimService
from app.services.idempotency_service import IdempotencyService

READ = [Depends(require(Permission.TRADE_READ))]
WRITE = [Depends(require(Permission.TRADE_WRITE))]
SCREENS = screens("CLM-01", "CLM-02")
ITEM = "/{claim_id}"

Limit = Annotated[int | None, Query(ge=1, le=200)]
IfMatch = Annotated[str | None, Header()]
IdemKey = Annotated[str | None, Header()]
Service = Annotated[ClaimService, Depends(get_claim_service)]

router = APIRouter(prefix="/claims", tags=["claims"])


@router.get(
    "",
    response_model=Page[ClaimRead] | ClaimBoard,
    dependencies=READ,
    summary="Claims, newest first, or a board grouped by status, kind or direction",
    openapi_extra=SCREENS,
)
async def list_claims(
    service: Service,
    q: Annotated[
        str | None,
        Query(max_length=200, description="Search the reference, title and counterparty"),
    ] = None,
    kind: ClaimKind | None = None,
    direction: ClaimDirection | None = None,
    status_: Annotated[list[ClaimStatus] | None, Query(alias="status")] = None,
    party_id: Annotated[uuid.UUID | None, Query(description="The counterparty party")] = None,
    shipment_id: uuid.UUID | None = None,
    policy_id: uuid.UUID | None = None,
    open_: Annotated[
        bool | None,
        Query(alias="open", description="Only claims not yet settled, rejected or withdrawn"),
    ] = None,
    include_archived: Annotated[
        bool, Query(description="Also list archived claims (workspace admins).")
    ] = False,
    group_by: Annotated[
        ClaimGroupBy | None,
        Query(description="A board: groups with counts and claimed totals per currency"),
    ] = None,
    cursor: str | None = None,
    limit: Annotated[
        int | None, Query(ge=1, le=200, description="Page size, or claims per board group")
    ] = None,
) -> Page[ClaimRead] | ClaimBoard:
    filters = ClaimFilter(
        q=q.strip() if q and q.strip() else None,
        kind=kind,
        direction=direction,
        statuses=tuple(status_) if status_ else None,
        party_id=party_id,
        shipment_id=shipment_id,
        policy_id=policy_id,
        open=open_,
        include_archived=include_archived,
    )
    return await service.list(filters=filters, group_by=group_by, cursor=cursor, limit=limit)


@router.post(
    "",
    response_model=ClaimDetail,
    status_code=status.HTTP_201_CREATED,
    dependencies=WRITE,
    summary="Record a claim received from a buyer or filed with an insurer, carrier or supplier",
    openapi_extra=SCREENS,
)
async def create_claim(
    body: ClaimCreate,
    request: Request,
    response: Response,
    service: Service,
    idempotency: IdempotencyService = Depends(get_idempotency_service),
    idempotency_key: IdemKey = None,
) -> ClaimDetail:
    result = await idempotency.run(
        idempotency_key,
        method="POST",
        path=request.url.path,
        body=body,
        status=status.HTTP_201_CREATED,
        call=lambda: service.create(body),
        model=ClaimDetail,
    )
    response.headers["ETag"] = etag_for(result.version)
    return result


@router.get(
    ITEM,
    response_model=ClaimDetail,
    dependencies=READ,
    summary="A claim with its survey, deadlines and timeline",
    openapi_extra=SCREENS,
)
async def get_claim(claim_id: uuid.UUID, response: Response, service: Service) -> ClaimDetail:
    result = await service.get(claim_id)
    response.headers["ETag"] = etag_for(result.version)
    return result


@router.patch(
    ITEM,
    response_model=ClaimDetail,
    dependencies=WRITE,
    summary="Edit a claim's details, amounts, dates, survey or root cause",
    openapi_extra=SCREENS,
)
async def update_claim(
    claim_id: uuid.UUID,
    body: ClaimUpdate,
    response: Response,
    service: Service,
    if_match: IfMatch = None,
) -> ClaimDetail:
    result = await service.update(claim_id, body, expected_version=parse_if_match(if_match))
    response.headers["ETag"] = etag_for(result.version)
    return result


@router.post(
    f"{ITEM}/transitions",
    response_model=ClaimDetail,
    dependencies=WRITE,
    summary="Move a claim along its workflow (rejecting or withdrawing it needs a reason)",
    openapi_extra=SCREENS,
)
async def transition_claim(
    claim_id: uuid.UUID,
    body: ClaimTransition,
    response: Response,
    service: Service,
    if_match: IfMatch = None,
) -> ClaimDetail:
    """`settled` is reached only by recording the settlement (422 `use_settlement`)."""
    result = await service.transition(claim_id, body, expected_version=parse_if_match(if_match))
    response.headers["ETag"] = etag_for(result.version)
    return result


@router.delete(
    ITEM,
    status_code=status.HTTP_204_NO_CONTENT,
    dependencies=WRITE,
    summary="Archive a draft, rejected or withdrawn claim",
    openapi_extra=SCREENS,
)
async def archive_claim(claim_id: uuid.UUID, service: Service, if_match: IfMatch = None) -> None:
    await service.archive(claim_id, expected_version=parse_if_match(if_match))


# --- #322 claim evidence
@router.post(
    f"{ITEM}/evidence",
    response_model=ClaimEvidenceRead,
    status_code=status.HTTP_201_CREATED,
    dependencies=WRITE,
    summary="Attach a file or an existing document to a claim as evidence",
    openapi_extra=SCREENS,
)
async def add_claim_evidence(
    claim_id: uuid.UUID,
    service: Service,
    kind: Annotated[ClaimEvidenceKind, Form()],
    file: Annotated[
        UploadFile | None, File(description="PDF, PNG, JPEG, TIFF, HEIC, DOCX, XLSX, MSG or EML")
    ] = None,
    document_id: Annotated[uuid.UUID | None, Form()] = None,
    note: Annotated[str | None, Form(max_length=500)] = None,
) -> ClaimEvidenceRead:
    """Either `file` (stored like every document) or `document_id` (an existing document, not
    copied): 422 `evidence_file_or_document` otherwise; 415 for a type documents don't take."""
    try:
        data = ClaimEvidenceInput(kind=kind, document_id=document_id, note=note or None)
    except ValidationError as exc:
        raise RequestValidationError(
            [{**e, "loc": ("body", *e["loc"])} for e in exc.errors(include_url=False)]
        ) from None
    upload = None
    if file is not None:
        content = await read_capped(file, get_settings().document_max_bytes)
        upload = UploadedFile(file.filename, file.content_type, content)
    return await service.add_evidence(claim_id, data, upload)


@router.delete(
    f"{ITEM}/evidence/{{evidence_id}}",
    status_code=status.HTTP_204_NO_CONTENT,
    dependencies=WRITE,
    summary="Remove evidence from a claim (the document is kept)",
    openapi_extra=SCREENS,
)
async def remove_claim_evidence(
    claim_id: uuid.UUID, evidence_id: uuid.UUID, service: Service
) -> None:
    await service.remove_evidence(claim_id, evidence_id)


# --- end #322


# Where app/api/v1/router.py includes this module's routers (#799).
ROUTER_ORDER: Final[int] = 1160

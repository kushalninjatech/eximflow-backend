"""Inward remittances (India: IRMs) and realisation certificates (India: e-BRC) — thin
(RLS-02/03/04; ADR 0104). Amounts are finance data: reads need `finance:read`, writes
`finance:write`. Nothing here sends anything to a bank or a government system."""

from __future__ import annotations

import uuid
from typing import Annotated, Final

from fastapi import APIRouter, Depends, File, Header, Query, Request, Response, UploadFile, status

from app.api.deps import (
    get_certificate_service,
    get_idempotency_service,
    get_remittance_service,
    require,
)
from app.api.screens import screens
from app.api.uploads import read_capped
from app.core.http import etag_for, parse_if_match
from app.core.payment_constants import CertificateMatch, RemittanceStatus
from app.core.permissions import Permission
from app.schemas.pagination import Page
from app.schemas.payments import (
    CertificateImportResult,
    CertificateRead,
    RemittanceAllocate,
    RemittanceCreate,
    RemittanceDetail,
    RemittanceRead,
)
from app.services.certificate_service import MAX_BYTES, CertificateService
from app.services.idempotency_service import IdempotencyService
from app.services.remittance_service import RemittanceService

FINANCE_READ = [Depends(require(Permission.FINANCE_READ))]
FINANCE_WRITE = [Depends(require(Permission.FINANCE_WRITE))]
Limit = Annotated[int | None, Query(ge=1, le=200)]
IfMatch = Annotated[str | None, Header()]
IdemKey = Annotated[str | None, Header()]

irms_router = APIRouter(prefix="/irms", tags=["payments"])
ebrcs_router = APIRouter(prefix="/ebrcs", tags=["payments"])


@irms_router.get(
    "",
    response_model=Page[RemittanceRead],
    dependencies=FINANCE_READ,
    openapi_extra=screens("RLS-02", "RLS-03"),
)
async def list_irms(
    status_: Annotated[list[RemittanceStatus] | None, Query(alias="status")] = None,
    customer_id: uuid.UUID | None = None,
    payment_id: uuid.UUID | None = None,
    q: Annotated[str | None, Query(max_length=100)] = None,
    cursor: str | None = None,
    limit: Limit = None,
    service: RemittanceService = Depends(get_remittance_service),
) -> Page[RemittanceRead]:
    return await service.list(
        statuses=status_,
        customer_id=customer_id,
        payment_id=payment_id,
        q=q,
        cursor=cursor,
        limit=limit,
    )


@irms_router.post(
    "",
    response_model=RemittanceDetail,
    status_code=status.HTTP_201_CREATED,
    dependencies=FINANCE_WRITE,
    openapi_extra=screens("RLS-02", "RLS-03"),
)
async def create_irm(
    body: RemittanceCreate,
    request: Request,
    response: Response,
    idempotency_key: IdemKey = None,
    service: RemittanceService = Depends(get_remittance_service),
    idempotency: IdempotencyService = Depends(get_idempotency_service),
) -> RemittanceDetail:
    """Record an inward remittance message as the bank reported it."""
    result = await idempotency.run(
        idempotency_key,
        method="POST",
        path=request.url.path,
        body=body,
        status=status.HTTP_201_CREATED,
        call=lambda: service.create(body),
        model=RemittanceDetail,
    )
    response.headers["ETag"] = etag_for(result.version)
    return result


@irms_router.get(
    "/{irm_id}",
    response_model=RemittanceDetail,
    dependencies=FINANCE_READ,
    openapi_extra=screens("RLS-02", "RLS-03"),
)
async def get_irm(
    irm_id: uuid.UUID,
    response: Response,
    service: RemittanceService = Depends(get_remittance_service),
) -> RemittanceDetail:
    result = await service.get(irm_id)
    response.headers["ETag"] = etag_for(result.version)
    return result


@irms_router.post(
    "/{irm_id}/allocations",
    response_model=RemittanceDetail,
    dependencies=FINANCE_WRITE,
    openapi_extra=screens("RLS-02", "RLS-03"),
)
async def allocate_irm(
    irm_id: uuid.UUID,
    body: RemittanceAllocate,
    response: Response,
    if_match: IfMatch = None,
    service: RemittanceService = Depends(get_remittance_service),
) -> RemittanceDetail:
    """Map parts of the remittance to invoices and shipping bills (If-Match: its ETag)."""
    result = await service.allocate(irm_id, body, expected_version=parse_if_match(if_match))
    response.headers["ETag"] = etag_for(result.version)
    return result


@irms_router.delete(
    "/{irm_id}/allocations/{allocation_id}",
    response_model=RemittanceDetail,
    dependencies=FINANCE_WRITE,
    openapi_extra=screens("RLS-02", "RLS-03"),
)
async def undo_irm_allocation(
    irm_id: uuid.UUID,
    allocation_id: uuid.UUID,
    response: Response,
    reason: Annotated[str | None, Query(min_length=1, max_length=500)] = None,
    if_match: IfMatch = None,
    service: RemittanceService = Depends(get_remittance_service),
) -> RemittanceDetail:
    """Undo a mapping; it stays in the history as reversed."""
    result = await service.undo(
        irm_id, allocation_id, expected_version=parse_if_match(if_match), reason=reason
    )
    response.headers["ETag"] = etag_for(result.version)
    return result


@ebrcs_router.post(
    "/import",
    response_model=CertificateImportResult,
    status_code=status.HTTP_201_CREATED,
    dependencies=FINANCE_WRITE,
    openapi_extra=screens("RLS-04"),
)
async def import_ebrcs(
    file: Annotated[UploadFile, File()],
    service: CertificateService = Depends(get_certificate_service),
) -> CertificateImportResult:
    """Import realisation certificates (India: the e-BRC details from the DGFT portal, as JSON,
    CSV or XLSX); each is matched to the realisation records it proves. Nothing is filed."""
    data = await read_capped(file, MAX_BYTES)
    return await service.import_file(file.filename or "upload", data)


@ebrcs_router.get(
    "",
    response_model=Page[CertificateRead],
    dependencies=FINANCE_READ,
    openapi_extra=screens("RLS-04"),
)
async def list_ebrcs(
    match_status: Annotated[list[CertificateMatch] | None, Query()] = None,
    q: Annotated[str | None, Query(max_length=100)] = None,
    cursor: str | None = None,
    limit: Limit = None,
    service: CertificateService = Depends(get_certificate_service),
) -> Page[CertificateRead]:
    """Imported certificates; those not matched wait here for a person."""
    return await service.list(match_statuses=match_status, q=q, cursor=cursor, limit=limit)


routers = (irms_router, ebrcs_router)


# Where app/api/v1/router.py includes this module's routers (#799).
EXTRA_ROUTERS: Final[tuple[tuple[int, APIRouter], ...]] = (
    (830, irms_router),
    (840, ebrcs_router),
)

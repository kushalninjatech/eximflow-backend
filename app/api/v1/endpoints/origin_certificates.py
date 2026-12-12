"""Certificates of origin on a shipment (DOC-14, PRN-12; ADR 0359) — thin.

Reading needs `trade:read`; writing `documents:write`. Certificates are versioned: PATCH and
transitions require `If-Match` (428 without, 412 when stale) and answer with an `ETag`; the create
accepts an `Idempotency-Key`. The issued certificate itself is uploaded as a document of type
`COO_CERT` (`POST /documents`) and linked when the certificate is marked issued.
"""

from __future__ import annotations

import uuid
from typing import Annotated, Final

from fastapi import APIRouter, Depends, Header, Query, Request, Response, status

from app.api.deps import get_idempotency_service, get_origin_certificate_service, require
from app.api.screens import screens
from app.core.http import etag_for, parse_if_match
from app.core.permissions import Permission
from app.schemas.common import CountryCode
from app.schemas.origin_certificate import (
    OriginCertificateCreate,
    OriginCertificateRead,
    OriginCertificateTransition,
    OriginCertificateUpdate,
    OriginFormSpec,
)
from app.services.idempotency_service import IdempotencyService
from app.services.origin_certificate_service import OriginCertificateService

router = APIRouter(prefix="/shipments", tags=["documents"])

READ = [Depends(require(Permission.TRADE_READ))]
WRITE = [Depends(require(Permission.DOCUMENTS_WRITE))]
Service = Annotated[OriginCertificateService, Depends(get_origin_certificate_service)]
IfMatch = Annotated[str | None, Header()]
COLLECTION = "/{shipment_id}/origin-certificates"
ITEM = COLLECTION + "/{certificate_id}"
SCREENS = screens("DOC-14", "PRN-12")


@router.get(
    COLLECTION,
    response_model=list[OriginCertificateRead],
    dependencies=READ,
    operation_id="list_origin_certificates",
    summary="The shipment's certificates of origin, oldest first",
    openapi_extra=SCREENS,
)
async def list_origin_certificates(
    shipment_id: uuid.UUID, service: Service
) -> list[OriginCertificateRead]:
    return await service.list(shipment_id)


@router.get(
    "/{shipment_id}/origin-forms",
    response_model=list[OriginFormSpec],
    dependencies=READ,
    operation_id="list_origin_forms",
    summary="Certificate-of-origin forms the exporting country's pack lists",
    description=(
        "For the shipment's origin and destination unless other countries are given. Empty when"
        " the pack lists no forms: then any form code with a name is accepted."
    ),
    openapi_extra=SCREENS,
)
async def list_origin_forms(
    shipment_id: uuid.UUID,
    service: Service,
    exporting_country: Annotated[CountryCode | None, Query()] = None,
    importing_country: Annotated[CountryCode | None, Query()] = None,
) -> list[OriginFormSpec]:
    return await service.forms(
        shipment_id, exporting_country=exporting_country, importing_country=importing_country
    )


@router.post(
    COLLECTION,
    response_model=OriginCertificateRead,
    status_code=status.HTTP_201_CREATED,
    dependencies=WRITE,
    operation_id="create_origin_certificate",
    summary="Record a certificate of origin for some of the shipment's lines (a draft)",
    openapi_extra=SCREENS,
)
async def create_origin_certificate(
    shipment_id: uuid.UUID,
    body: OriginCertificateCreate,
    request: Request,
    response: Response,
    service: Service,
    idempotency: Annotated[IdempotencyService, Depends(get_idempotency_service)],
    idempotency_key: Annotated[str | None, Header()] = None,
) -> OriginCertificateRead:
    result = await idempotency.run(
        idempotency_key,
        method="POST",
        path=request.url.path,
        body=body,
        status=status.HTTP_201_CREATED,
        call=lambda: service.create(shipment_id, body),
        model=OriginCertificateRead,
    )
    response.headers["ETag"] = etag_for(result.version)
    return result


@router.patch(
    ITEM,
    response_model=OriginCertificateRead,
    dependencies=WRITE,
    operation_id="update_origin_certificate",
    summary="Edit a certificate: form, agreement, issuing body and lines while a draft",
    openapi_extra=SCREENS,
)
async def update_origin_certificate(
    shipment_id: uuid.UUID,
    certificate_id: uuid.UUID,
    body: OriginCertificateUpdate,
    response: Response,
    service: Service,
    if_match: IfMatch = None,
) -> OriginCertificateRead:
    result = await service.update(
        shipment_id, certificate_id, body, expected_version=parse_if_match(if_match)
    )
    response.headers["ETag"] = etag_for(result.version)
    return result


@router.post(
    ITEM + "/transitions",
    response_model=OriginCertificateRead,
    dependencies=WRITE,
    operation_id="transition_origin_certificate",
    summary="Mark a certificate applied, issued (number and date), rejected or cancelled",
    description=(
        "Issued needs the certificate number and date, locks the form and lines, and satisfies"
        " the shipment's certificate-of-origin requirement. Rejected and cancelled need a reason."
    ),
    openapi_extra=SCREENS,
)
async def transition_origin_certificate(
    shipment_id: uuid.UUID,
    certificate_id: uuid.UUID,
    body: OriginCertificateTransition,
    response: Response,
    service: Service,
    if_match: IfMatch = None,
) -> OriginCertificateRead:
    result = await service.transition(
        shipment_id, certificate_id, body, expected_version=parse_if_match(if_match)
    )
    response.headers["ETag"] = etag_for(result.version)
    return result


# Where app/api/v1/router.py includes this module's routers (#799).
ROUTER_ORDER: Final[int] = 1420

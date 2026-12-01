"""Letters of credit from MT700 text, and amendments — thin."""

from __future__ import annotations

import uuid
from typing import Annotated

from fastapi import APIRouter, Body, Depends, Header, Query, Request, Response, status

from app.api.deps import get_idempotency_service, get_letter_of_credit_service, require
from app.api.screens import screens
from app.core.http import etag_for
from app.core.permissions import Permission
from app.core.rules_constants import LCStatus
from app.schemas.letter_of_credit import (
    LCAmendmentCreate,
    LCAmendmentDecision,
    LCAmendmentRead,
    LCCreate,
    LCRead,
)
from app.schemas.pagination import Page
from app.services.idempotency_service import IdempotencyService
from app.services.letter_of_credit_service import LetterOfCreditService

router = APIRouter(prefix="/letters-of-credit", tags=["letters of credit"])

READ = [Depends(require(Permission.TRADE_READ))]
WRITE = [Depends(require(Permission.TRADE_WRITE))]
Service = Annotated[LetterOfCreditService, Depends(get_letter_of_credit_service)]


@router.post(
    "",
    response_model=LCRead,
    status_code=status.HTTP_201_CREATED,
    dependencies=WRITE,
    openapi_extra=screens("LC-02"),
)
async def create_letter_of_credit(
    body: LCCreate,
    request: Request,
    response: Response,
    service: Service,
    idempotency: Annotated[IdempotencyService, Depends(get_idempotency_service)],
    idempotency_key: Annotated[str | None, Header()] = None,
) -> LCRead:
    lc = await idempotency.run(
        idempotency_key,
        method="POST",
        path=request.url.path,
        body=body,
        status=status.HTTP_201_CREATED,
        call=lambda: service.create(body),
        model=LCRead,
    )
    response.headers["ETag"] = etag_for(lc.version)
    return lc


@router.get(
    "", response_model=Page[LCRead], dependencies=READ, openapi_extra=screens("LC-01", "LC-03")
)
async def list_letters_of_credit(
    service: Service,
    shipment_id: uuid.UUID | None = None,
    status_: Annotated[LCStatus | None, Query(alias="status")] = None,
    cursor: str | None = None,
    limit: Annotated[int | None, Query(ge=1, le=200)] = None,
) -> Page[LCRead]:
    return await service.list_lcs(
        shipment_id=shipment_id, status=status_, cursor=cursor, limit=limit
    )


@router.get(
    "/{letter_of_credit_id}",
    response_model=LCRead,
    dependencies=READ,
    openapi_extra=screens("LC-01", "LC-03"),
)
async def get_letter_of_credit(
    letter_of_credit_id: uuid.UUID, response: Response, service: Service
) -> LCRead:
    lc = await service.get(letter_of_credit_id)
    response.headers["ETag"] = etag_for(lc.version)
    return lc


@router.get(
    "/{letter_of_credit_id}/amendments",
    response_model=list[LCAmendmentRead],
    dependencies=READ,
    openapi_extra=screens("LC-03d", "LC-05"),
)
async def list_lc_amendments(
    letter_of_credit_id: uuid.UUID, service: Service
) -> list[LCAmendmentRead]:
    return await service.list_amendments(letter_of_credit_id)


@router.post(
    "/{letter_of_credit_id}/amendments",
    response_model=LCAmendmentRead,
    status_code=status.HTTP_201_CREATED,
    dependencies=WRITE,
    openapi_extra=screens("LC-03d", "LC-05"),
)
async def add_lc_amendment(
    letter_of_credit_id: uuid.UUID, body: LCAmendmentCreate, service: Service
) -> LCAmendmentRead:
    return await service.add_amendment(letter_of_credit_id, body)


@router.post(
    "/{letter_of_credit_id}/amendments/{amendment_id}/accept",
    response_model=LCAmendmentRead,
    dependencies=WRITE,
    openapi_extra=screens("LC-03d", "LC-05"),
)
async def accept_lc_amendment(
    letter_of_credit_id: uuid.UUID,
    amendment_id: uuid.UUID,
    service: Service,
    body: Annotated[LCAmendmentDecision | None, Body()] = None,
) -> LCAmendmentRead:
    return await service.accept_amendment(
        letter_of_credit_id, amendment_id, body.note if body else None
    )


@router.post(
    "/{letter_of_credit_id}/amendments/{amendment_id}/reject",
    response_model=LCAmendmentRead,
    dependencies=WRITE,
    openapi_extra=screens("LC-03d", "LC-05"),
)
async def reject_lc_amendment(
    letter_of_credit_id: uuid.UUID,
    amendment_id: uuid.UUID,
    service: Service,
    body: Annotated[LCAmendmentDecision | None, Body()] = None,
) -> LCAmendmentRead:
    return await service.reject_amendment(
        letter_of_credit_id, amendment_id, body.note if body else None
    )

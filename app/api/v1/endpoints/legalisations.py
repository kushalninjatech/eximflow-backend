"""Legalisation tracking on a shipment's documents (ADR 0361, DOC-15) — thin.

Jobs are a child collection of the shipment: reads need `trade:read`, writes `documents:write`.
Every write is guarded by `If-Match` on the job (steps included); creating takes an
`Idempotency-Key`.
"""

from __future__ import annotations

import uuid
from typing import Annotated, Final

from fastapi import APIRouter, Depends, Header, Request, Response, status

from app.api.deps import get_idempotency_service, get_legalisation_service, require
from app.api.screens import screens
from app.core.http import etag_for, parse_if_match
from app.core.permissions import Permission
from app.schemas.legalisation import (
    LegalisationCreate,
    LegalisationJobRead,
    LegalisationStepUpdate,
    LegalisationUpdate,
)
from app.services.idempotency_service import IdempotencyService
from app.services.legalisation_service import LegalisationService

READ = [Depends(require(Permission.TRADE_READ))]
WRITE = [Depends(require(Permission.DOCUMENTS_WRITE))]
SCREENS = screens("DOC-15")
ITEM = "/{job_id}"

IfMatch = Annotated[str | None, Header()]
IdemKey = Annotated[str | None, Header()]
Service = Annotated[LegalisationService, Depends(get_legalisation_service)]

router = APIRouter(
    prefix="/shipments/{shipment_id}/legalisations",
    tags=["documents"],
)


@router.get(
    "",
    response_model=list[LegalisationJobRead],
    dependencies=READ,
    summary="The shipment's legalisation jobs with their steps, dates and fees",
    operation_id="list_legalisations",
    openapi_extra=SCREENS,
)
async def list_legalisations(shipment_id: uuid.UUID, service: Service) -> list[LegalisationJobRead]:
    return await service.list(shipment_id)


@router.post(
    "",
    response_model=LegalisationJobRead,
    status_code=status.HTTP_201_CREATED,
    dependencies=WRITE,
    summary="Start legalising some of the shipment's documents (steps default from buyer rules)",
    operation_id="create_legalisation",
    openapi_extra=SCREENS,
)
async def create_legalisation(
    shipment_id: uuid.UUID,
    body: LegalisationCreate,
    request: Request,
    response: Response,
    service: Service,
    idempotency: IdempotencyService = Depends(get_idempotency_service),
    idempotency_key: IdemKey = None,
) -> LegalisationJobRead:
    result = await idempotency.run(
        idempotency_key,
        method="POST",
        path=request.url.path,
        body=body,
        status=status.HTTP_201_CREATED,
        call=lambda: service.create(shipment_id, body),
        model=LegalisationJobRead,
    )
    response.headers["ETag"] = etag_for(result.version)
    return result


@router.patch(
    ITEM,
    response_model=LegalisationJobRead,
    dependencies=WRITE,
    summary="Edit a job's needed-by date, note, documents or (while all pending) its steps",
    operation_id="update_legalisation",
    openapi_extra=SCREENS,
)
async def update_legalisation(
    shipment_id: uuid.UUID,
    job_id: uuid.UUID,
    body: LegalisationUpdate,
    response: Response,
    service: Service,
    if_match: IfMatch = None,
) -> LegalisationJobRead:
    result = await service.update(
        shipment_id, job_id, body, expected_version=parse_if_match(if_match)
    )
    response.headers["ETag"] = etag_for(result.version)
    return result


@router.patch(
    f"{ITEM}/steps/{{step_id}}",
    response_model=LegalisationJobRead,
    dependencies=WRITE,
    summary="Move a step along (submitted, done, rejected with a reason) and record its fee",
    operation_id="update_legalisation_step",
    openapi_extra=SCREENS,
)
async def update_legalisation_step(
    shipment_id: uuid.UUID,
    job_id: uuid.UUID,
    step_id: uuid.UUID,
    body: LegalisationStepUpdate,
    response: Response,
    service: Service,
    if_match: IfMatch = None,
) -> LegalisationJobRead:
    """`If-Match` carries the job's version: a step change bumps it."""
    result = await service.update_step(
        shipment_id, job_id, step_id, body, expected_version=parse_if_match(if_match)
    )
    response.headers["ETag"] = etag_for(result.version)
    return result


@router.delete(
    ITEM,
    status_code=status.HTTP_204_NO_CONTENT,
    dependencies=WRITE,
    summary="Archive a legalisation job",
    operation_id="archive_legalisation",
    openapi_extra=SCREENS,
)
async def archive_legalisation(
    shipment_id: uuid.UUID, job_id: uuid.UUID, service: Service, if_match: IfMatch = None
) -> None:
    await service.archive(shipment_id, job_id, expected_version=parse_if_match(if_match))


# Where app/api/v1/router.py includes this module's routers (#799).
ROUTER_ORDER: Final[int] = 1430

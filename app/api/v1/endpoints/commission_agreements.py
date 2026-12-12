"""Commission agreements with sales representatives (ADR 0411) — thin.

Master data: reads need `master:read`, writes `master:write`. Rates and amounts read as null, and
writes are 403 `costs_hidden`, for callers who can't see costs and margins on sales orders.
"""

from __future__ import annotations

import uuid
from typing import Annotated, Final

from fastapi import APIRouter, Depends, Header, Query, Request, Response, status

from app.api.deps import get_commission_agreement_service, get_idempotency_service, require
from app.api.screens import screens
from app.core.http import etag_for, parse_if_match
from app.core.order_constants import CommissionAgreementStatus
from app.core.permissions import Permission
from app.schemas.commission import (
    CommissionAgreementCreate,
    CommissionAgreementRead,
    CommissionAgreementUpdate,
)
from app.schemas.pagination import Page
from app.services.commission_agreement_service import CommissionAgreementService
from app.services.idempotency_service import IdempotencyService

READ = [Depends(require(Permission.MASTER_READ))]
WRITE = [Depends(require(Permission.MASTER_WRITE))]
# The party record's Commission tab (new; the frontend ticket of this epic adds it).
SCREENS = screens("PTY-03l")
ITEM = "/{agreement_id}"

Limit = Annotated[int | None, Query(ge=1, le=200)]
IfMatch = Annotated[str | None, Header()]
IdemKey = Annotated[str | None, Header()]
Service = Annotated[CommissionAgreementService, Depends(get_commission_agreement_service)]

router = APIRouter(prefix="/commission-agreements", tags=["commission-agreements"])


@router.get(
    "",
    response_model=Page[CommissionAgreementRead],
    dependencies=READ,
    summary="Commission agreements, earliest start first",
    openapi_extra=SCREENS,
)
async def list_commission_agreements(
    service: Service,
    agent_id: Annotated[
        uuid.UUID | None, Query(description="Only this sales representative's agreements")
    ] = None,
    status_: Annotated[list[CommissionAgreementStatus] | None, Query(alias="status")] = None,
    cursor: str | None = None,
    limit: Limit = None,
) -> Page[CommissionAgreementRead]:
    return await service.list(agent_id=agent_id, statuses=status_, cursor=cursor, limit=limit)


@router.post(
    "",
    response_model=CommissionAgreementRead,
    status_code=status.HTTP_201_CREATED,
    dependencies=WRITE,
    summary="Add a commission agreement with a sales representative",
    openapi_extra=SCREENS,
)
async def create_commission_agreement(
    body: CommissionAgreementCreate,
    request: Request,
    response: Response,
    service: Service,
    idempotency: IdempotencyService = Depends(get_idempotency_service),
    idempotency_key: IdemKey = None,
) -> CommissionAgreementRead:
    """A rate (percent) for `fob_value` / `invoice_value`; an amount and currency for
    `fixed_per_unit` / `fixed_per_order` (else 422 `basis_fields_invalid`)."""
    result = await idempotency.run(
        idempotency_key,
        method="POST",
        path=request.url.path,
        body=body,
        status=status.HTTP_201_CREATED,
        call=lambda: service.create(body),
        model=CommissionAgreementRead,
    )
    response.headers["ETag"] = etag_for(result.version)
    return result


@router.get(
    ITEM,
    response_model=CommissionAgreementRead,
    dependencies=READ,
    summary="A commission agreement",
    openapi_extra=SCREENS,
)
async def get_commission_agreement(
    agreement_id: uuid.UUID, response: Response, service: Service
) -> CommissionAgreementRead:
    result = await service.get(agreement_id)
    response.headers["ETag"] = etag_for(result.version)
    return result


@router.patch(
    ITEM,
    response_model=CommissionAgreementRead,
    dependencies=WRITE,
    summary="Change a commission agreement",
    openapi_extra=SCREENS,
)
async def update_commission_agreement(
    agreement_id: uuid.UUID,
    body: CommissionAgreementUpdate,
    response: Response,
    service: Service,
    if_match: IfMatch = None,
) -> CommissionAgreementRead:
    result = await service.update(agreement_id, body, expected_version=parse_if_match(if_match))
    response.headers["ETag"] = etag_for(result.version)
    return result


@router.delete(
    ITEM,
    status_code=status.HTTP_204_NO_CONTENT,
    dependencies=WRITE,
    summary="Archive a commission agreement (409 while an open order uses it)",
    openapi_extra=SCREENS,
)
async def archive_commission_agreement(
    agreement_id: uuid.UUID, service: Service, if_match: IfMatch = None
) -> None:
    await service.archive(agreement_id, expected_version=parse_if_match(if_match))


# Where app/api/v1/router.py includes this module's routers (#799).
ROUTER_ORDER: Final[int] = 1250

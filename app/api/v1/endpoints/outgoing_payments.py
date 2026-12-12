"""Payments out: supplier advances and payments, recorded, never made (ADR 0122) — thin.

Reads need `finance:read` or `trade:read` and then cost visibility (403 `costs_hidden`, ADR 0025);
writes need `finance:write`.
"""

from __future__ import annotations

import uuid
from typing import Annotated, Final

from fastapi import APIRouter, Depends, Header, Query, Request, Response, status

from app.api.deps import (
    get_idempotency_service,
    get_outgoing_payment_service,
    require,
    require_any,
)
from app.api.screens import screens
from app.core.http import etag_for, parse_if_match
from app.core.money_constants import OutgoingPaymentKind, OutgoingPaymentStatus
from app.core.permissions import Permission
from app.schemas.common import CurrencyCode
from app.schemas.money import (
    OutgoingPaymentCreate,
    OutgoingPaymentRead,
    OutgoingPaymentTransitionRequest,
    OutgoingPaymentUpdate,
)
from app.schemas.pagination import Page
from app.services.idempotency_service import IdempotencyService
from app.services.outgoing_payment_service import OutgoingPaymentService

READ = [Depends(require_any(Permission.FINANCE_READ, Permission.TRADE_READ))]
WRITE = [Depends(require(Permission.FINANCE_WRITE))]
SCREENS = screens("PO-02", "PO-05")

Limit = Annotated[int | None, Query(ge=1, le=200)]
IfMatch = Annotated[str | None, Header()]
IdemKey = Annotated[str | None, Header()]

router = APIRouter(prefix="/outgoing-payments", tags=["outgoing-payments"])


@router.get("", response_model=Page[OutgoingPaymentRead], dependencies=READ, openapi_extra=SCREENS)
async def list_outgoing_payments(
    status_: Annotated[list[OutgoingPaymentStatus] | None, Query(alias="status")] = None,
    kind: Annotated[list[OutgoingPaymentKind] | None, Query()] = None,
    payee_party_id: uuid.UUID | None = None,
    purchase_order_id: uuid.UUID | None = None,
    currency: CurrencyCode | None = None,
    cursor: str | None = None,
    limit: Limit = None,
    service: OutgoingPaymentService = Depends(get_outgoing_payment_service),
) -> Page[OutgoingPaymentRead]:
    return await service.list(
        statuses=status_,
        kinds=kind,
        payee_party_id=payee_party_id,
        purchase_order_id=purchase_order_id,
        currency=currency,
        cursor=cursor,
        limit=limit,
    )


@router.post(
    "",
    response_model=OutgoingPaymentRead,
    status_code=status.HTTP_201_CREATED,
    dependencies=WRITE,
    openapi_extra=SCREENS,
)
async def create_outgoing_payment(
    body: OutgoingPaymentCreate,
    request: Request,
    response: Response,
    idempotency_key: IdemKey = None,
    service: OutgoingPaymentService = Depends(get_outgoing_payment_service),
    idempotency: IdempotencyService = Depends(get_idempotency_service),
) -> OutgoingPaymentRead:
    """Record an advance or payment to a supplier (`record: true` when the money already left);
    nothing is paid by EximFlow."""
    result = await idempotency.run(
        idempotency_key,
        method="POST",
        path=request.url.path,
        body=body,
        status=status.HTTP_201_CREATED,
        call=lambda: service.create(body),
        model=OutgoingPaymentRead,
    )
    response.headers["ETag"] = etag_for(result.version)
    return result


@router.get(
    "/{outgoing_payment_id}",
    response_model=OutgoingPaymentRead,
    dependencies=READ,
    openapi_extra=SCREENS,
)
async def get_outgoing_payment(
    outgoing_payment_id: uuid.UUID,
    response: Response,
    service: OutgoingPaymentService = Depends(get_outgoing_payment_service),
) -> OutgoingPaymentRead:
    result = await service.get(outgoing_payment_id)
    response.headers["ETag"] = etag_for(result.version)
    return result


@router.patch(
    "/{outgoing_payment_id}",
    response_model=OutgoingPaymentRead,
    dependencies=WRITE,
    openapi_extra=SCREENS,
)
async def update_outgoing_payment(
    outgoing_payment_id: uuid.UUID,
    body: OutgoingPaymentUpdate,
    response: Response,
    if_match: IfMatch = None,
    service: OutgoingPaymentService = Depends(get_outgoing_payment_service),
) -> OutgoingPaymentRead:
    """Edit a draft; a recorded payment takes its notes and references only."""
    result = await service.update(
        outgoing_payment_id, body, expected_version=parse_if_match(if_match)
    )
    response.headers["ETag"] = etag_for(result.version)
    return result


@router.post(
    "/{outgoing_payment_id}/transitions",
    response_model=OutgoingPaymentRead,
    dependencies=WRITE,
    openapi_extra=SCREENS,
)
async def transition_outgoing_payment(
    outgoing_payment_id: uuid.UUID,
    body: OutgoingPaymentTransitionRequest,
    response: Response,
    if_match: IfMatch = None,
    service: OutgoingPaymentService = Depends(get_outgoing_payment_service),
) -> OutgoingPaymentRead:
    """Record a draft (the money left), or cancel with a reason."""
    result = await service.transition(
        outgoing_payment_id, body, expected_version=parse_if_match(if_match)
    )
    response.headers["ETag"] = etag_for(result.version)
    return result


# Where app/api/v1/router.py includes this module's routers (#799).
ROUTER_ORDER: Final[int] = 890

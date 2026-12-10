"""Advances against orders, an order's money and a buyer's statement (ADR 0121) — thin.

Holding and applying need `finance:write`. Advances and an order's money are read with
`finance:read` or `trade:read` (amounts null without `finance:read`, ADR 0044); a statement of
account needs `finance:read`.
"""

from __future__ import annotations

import uuid
from datetime import date
from typing import Annotated, Final

from fastapi import APIRouter, Depends, Header, Query, Response

from app.api.deps import (
    get_advance_service,
    get_payment_service,
    get_statement_service,
    require,
    require_any,
)
from app.api.screens import screens
from app.core.http import etag_for, parse_if_match
from app.core.money_constants import AdvanceStatus
from app.core.permissions import Permission
from app.schemas.advances import AdvanceApply, AdvanceApplyResult, AdvanceDetail, OrderMoney
from app.schemas.common import CurrencyCode
from app.schemas.money import AdvanceHold, AdvanceRead, AdvanceRelease, Statement
from app.schemas.pagination import Page
from app.schemas.payments import PaymentDetail
from app.services.advance_service import AdvanceService
from app.services.payment_service import PaymentService
from app.services.statement_service import StatementService

STATUS_READ = [Depends(require_any(Permission.FINANCE_READ, Permission.TRADE_READ))]
FINANCE_READ = [Depends(require(Permission.FINANCE_READ))]
FINANCE_WRITE = [Depends(require(Permission.FINANCE_WRITE))]
ADVANCE_SCREENS = screens("RCP-03", "SO-02f")

Limit = Annotated[int | None, Query(ge=1, le=200)]
IfMatch = Annotated[str | None, Header()]
Reason = Annotated[str | None, Query(min_length=1, max_length=500)]

router = APIRouter(prefix="/advances", tags=["payments"])
payment_advances_router = APIRouter(prefix="/payments", tags=["payments"])
order_money_router = APIRouter(prefix="/orders/sales-orders", tags=["payments"])
statement_router = APIRouter(prefix="/parties", tags=["payments"])


@payment_advances_router.post(
    "/{payment_id}/advances",
    response_model=PaymentDetail,
    dependencies=FINANCE_WRITE,
    openapi_extra=ADVANCE_SCREENS,
)
async def hold_payment_advance(
    payment_id: uuid.UUID,
    body: AdvanceHold,
    response: Response,
    if_match: IfMatch = None,
    service: PaymentService = Depends(get_payment_service),
) -> PaymentDetail:
    """Hold (part of) a receipt as an advance for a sales order, optionally answering its
    proforma invoice (If-Match: the payment's ETag, when sent)."""
    result = await service.hold_advance(
        payment_id,
        body,
        expected_version=parse_if_match(if_match) if if_match is not None else None,
    )
    response.headers["ETag"] = etag_for(result.version)
    return result


@router.get(
    "", response_model=Page[AdvanceRead], dependencies=STATUS_READ, openapi_extra=ADVANCE_SCREENS
)
async def list_advances(
    sales_order_id: uuid.UUID | None = None,
    customer_id: uuid.UUID | None = None,
    status_: Annotated[list[AdvanceStatus] | None, Query(alias="status")] = None,
    currency: CurrencyCode | None = None,
    cursor: str | None = None,
    limit: Limit = None,
    service: AdvanceService = Depends(get_advance_service),
) -> Page[AdvanceRead]:
    return await service.list(
        sales_order_id=sales_order_id,
        customer_id=customer_id,
        statuses=status_,
        currency=currency,
        cursor=cursor,
        limit=limit,
    )


@router.get(
    "/{advance_id}",
    response_model=AdvanceDetail,
    dependencies=STATUS_READ,
    openapi_extra=ADVANCE_SCREENS,
)
async def get_advance(
    advance_id: uuid.UUID,
    response: Response,
    service: AdvanceService = Depends(get_advance_service),
) -> AdvanceDetail:
    result = await service.get(advance_id)
    response.headers["ETag"] = etag_for(result.version)
    return result


@router.post(
    "/{advance_id}/apply",
    response_model=AdvanceApplyResult,
    dependencies=FINANCE_WRITE,
    openapi_extra=ADVANCE_SCREENS,
)
async def apply_advance(
    advance_id: uuid.UUID,
    body: AdvanceApply,
    response: Response,
    if_match: IfMatch = None,
    service: AdvanceService = Depends(get_advance_service),
) -> AdvanceApplyResult:
    """Apply the advance to commercial invoices of its order (partial, several at once)."""
    result = await service.apply(
        advance_id,
        body,
        expected_version=parse_if_match(if_match) if if_match is not None else None,
    )
    response.headers["ETag"] = etag_for(result.advance.version)
    return result


@router.delete(
    "/{advance_id}/applications/{allocation_id}",
    response_model=AdvanceDetail,
    dependencies=FINANCE_WRITE,
    openapi_extra=ADVANCE_SCREENS,
)
async def undo_advance_application(
    advance_id: uuid.UUID,
    allocation_id: uuid.UUID,
    response: Response,
    reason: Reason = None,
    if_match: IfMatch = None,
    service: AdvanceService = Depends(get_advance_service),
) -> AdvanceDetail:
    """Undo one application (If-Match: the advance's ETag); it stays in the history."""
    result = await service.undo_application(
        advance_id, allocation_id, expected_version=parse_if_match(if_match), reason=reason
    )
    response.headers["ETag"] = etag_for(result.version)
    return result


@router.post(
    "/{advance_id}/release",
    response_model=AdvanceDetail,
    dependencies=FINANCE_WRITE,
    openapi_extra=ADVANCE_SCREENS,
)
async def release_advance(
    advance_id: uuid.UUID,
    body: AdvanceRelease,
    response: Response,
    if_match: IfMatch = None,
    service: AdvanceService = Depends(get_advance_service),
) -> AdvanceDetail:
    """Give the advance back to its receipt (nothing may be applied) with a reason."""
    result = await service.release(advance_id, body, expected_version=parse_if_match(if_match))
    response.headers["ETag"] = etag_for(result.version)
    return result


@order_money_router.get(
    "/{sales_order_id}/money",
    response_model=OrderMoney,
    dependencies=STATUS_READ,
    openapi_extra=screens("SO-02f"),
)
async def get_sales_order_money(
    sales_order_id: uuid.UUID, service: AdvanceService = Depends(get_advance_service)
) -> OrderMoney:
    """The order's money: invoiced, advances received, applied and remaining, what is owed."""
    return await service.order_money(sales_order_id)


@statement_router.get(
    "/{party_id}/statement",
    response_model=Statement,
    dependencies=FINANCE_READ,
    openapi_extra=screens("PTY-03h"),
)
async def get_party_statement(
    party_id: uuid.UUID,
    currency: CurrencyCode | None = None,
    date_from: date | None = None,
    date_to: date | None = None,
    service: StatementService = Depends(get_statement_service),
) -> Statement:
    """Statement of account per currency, with advances (ADR 0121 §8)."""
    return await service.statement(
        party_id, currency=currency, date_from=date_from, date_to=date_to
    )


routers = (payment_advances_router, router, order_money_router, statement_router)


# Where app/api/v1/router.py includes this module's routers (#799).
ROUTER_ORDER: Final[int] = 860
EXTRA_ROUTERS: Final[tuple[tuple[int, APIRouter], ...]] = (
    (850, payment_advances_router),
    (870, order_money_router),
    (880, statement_router),
)

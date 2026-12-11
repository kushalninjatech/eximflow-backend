"""Commissions payable (ADR 0411, #260) — thin.

What sales representatives have earned on invoices, what is owed per representative, and settling
accrued items through one drafted payment out. Reads need `finance:read`, settling `finance:write`;
amounts read as null (and settling is 403 `costs_hidden`) for callers who can't see costs and
margins on sales orders.
"""

from __future__ import annotations

import uuid
from typing import Annotated

from fastapi import APIRouter, Depends, Header, Query, Request, Response, status

from app.api.deps import get_idempotency_service, require
from app.api.deps.commissions_payable import get_commission_accrual_service
from app.api.screens import screens
from app.core.money_constants import CommissionAccrualStatus
from app.core.permissions import Permission
from app.schemas.commission import (
    CommissionAccrualRead,
    CommissionSettleRequest,
    CommissionSettleResult,
    CommissionSummaryRow,
)
from app.schemas.pagination import Page
from app.services.commission_accrual_service import CommissionAccrualService
from app.services.idempotency_service import IdempotencyService

READ = [Depends(require(Permission.FINANCE_READ))]
WRITE = [Depends(require(Permission.FINANCE_WRITE))]
# The "Commissions" list under Money (new; the frontend ticket of this epic adds it).
SCREENS = screens("COM-01")

Limit = Annotated[int | None, Query(ge=1, le=200)]
IdemKey = Annotated[str | None, Header()]
Service = Annotated[CommissionAccrualService, Depends(get_commission_accrual_service)]

router = APIRouter(prefix="/commissions", tags=["commissions"])


@router.get(
    "",
    response_model=Page[CommissionAccrualRead],
    dependencies=READ,
    summary="Commission earned by sales representatives, newest first",
    openapi_extra=SCREENS,
)
async def list_commission_accruals(
    service: Service,
    agent_id: Annotated[uuid.UUID | None, Query(description="Only this representative's")] = None,
    status_: Annotated[CommissionAccrualStatus | None, Query(alias="status")] = None,
    sales_order_id: uuid.UUID | None = None,
    cursor: str | None = None,
    limit: Limit = None,
) -> Page[CommissionAccrualRead]:
    return await service.list(
        agent_id=agent_id,
        status=status_,
        sales_order_id=sales_order_id,
        cursor=cursor,
        limit=limit,
    )


@router.get(
    "/summary",
    response_model=list[CommissionSummaryRow],
    dependencies=READ,
    summary="What each sales representative is owed, per currency",
    openapi_extra=SCREENS,
)
async def commission_summary(
    service: Service,
    agent_id: Annotated[uuid.UUID | None, Query(description="Only this representative")] = None,
) -> list[CommissionSummaryRow]:
    return await service.summary(agent_id=agent_id)


@router.post(
    "/settle",
    response_model=CommissionSettleResult,
    status_code=status.HTTP_201_CREATED,
    dependencies=WRITE,
    summary="Settle owed commission with one drafted payment to the representative",
    openapi_extra=SCREENS,
)
async def settle_commissions(
    body: CommissionSettleRequest,
    request: Request,
    response: Response,
    service: Service,
    idempotency: IdempotencyService = Depends(get_idempotency_service),
    idempotency_key: IdemKey = None,
) -> CommissionSettleResult:
    """One representative and one currency; items already on a payment or settled are 409
    `accrual_not_settleable`. The payment is a draft: recording it settles the items, cancelling
    it frees them."""
    return await idempotency.run(
        idempotency_key,
        method="POST",
        path=request.url.path,
        body=body,
        status=status.HTTP_201_CREATED,
        call=lambda: service.settle(body.accrual_ids),
        model=CommissionSettleResult,
    )

"""AI credits for the workspace (ADR 0702, screen SET-16): the status for every member, the usage
breakdown, rates and ledger for owners and admins, and a member's request for more credits.
Never the internal cost. Thin."""

from __future__ import annotations

import uuid
from typing import Annotated, Final

from fastapi import APIRouter, Depends, Path, Query, status

from app.api.deps import get_credit_account_service, require
from app.api.screens import screens
from app.core.ai_credits import CreditEntryKind
from app.core.permissions import Permission
from app.schemas.ai_credits_workspace import (
    CreditEntryRead,
    CreditRequestCreate,
    CreditRequestRead,
    CreditsOverviewRead,
    CreditStatusRead,
)
from app.schemas.pagination import Page
from app.services.ai_credit_account_service import CreditAccountService

router = APIRouter(prefix="/billing/credits", tags=["ai credits"])

Service = Annotated[CreditAccountService, Depends(get_credit_account_service)]
Member = Depends(require(Permission.TENANT_READ))
Manager = Depends(require(Permission.SETTINGS_MANAGE))


@router.get(
    "/status",
    response_model=CreditStatusRead,
    summary="AI credit balance and state",
    dependencies=[Member],
    openapi_extra=screens("SET-16"),
)
async def get_credit_status(service: Service) -> CreditStatusRead:
    """The balance, its state (`not_metered`, `ok`, `low`, `exhausted`) and the open request,
    for every member."""
    return await service.status()


@router.get(
    "",
    response_model=CreditsOverviewRead,
    summary="AI credits: usage this cycle and the rate card",
    dependencies=[Manager],
    openapi_extra=screens("SET-16"),
)
async def get_credits(service: Service) -> CreditsOverviewRead:
    """Credits used this cycle by feature and by meter, and the current rate per meter."""
    return await service.overview()


@router.get(
    "/ledger",
    response_model=Page[CreditEntryRead],
    summary="AI credits ledger",
    dependencies=[Manager],
    openapi_extra=screens("SET-16"),
)
async def list_credit_ledger(
    service: Service,
    cursor: Annotated[str | None, Query(max_length=500)] = None,
    limit: Annotated[int, Query(ge=1, le=100)] = 50,
    kind: CreditEntryKind | None = None,
) -> Page[CreditEntryRead]:
    """Grants, top-ups, usage, adjustments and expiry, newest first."""
    return await service.ledger(cursor=cursor, limit=limit, kind=kind)


@router.post(
    "/requests",
    response_model=CreditRequestRead,
    status_code=status.HTTP_201_CREATED,
    summary="Ask the EximFlow team for more AI credits",
    dependencies=[Member],
    openapi_extra=screens("SET-16"),
)
async def request_credits(body: CreditRequestCreate, service: Service) -> CreditRequestRead:
    """One request open at a time (409 `credit_request_open`, with the open request's reference).
    The EximFlow team is emailed."""
    return await service.request_more(body)


@router.get(
    "/requests/{request_id}",
    response_model=CreditRequestRead,
    summary="A credit request",
    dependencies=[Member],
    openapi_extra=screens("SET-16"),
)
async def get_credit_request(
    request_id: Annotated[uuid.UUID, Path()], service: Service
) -> CreditRequestRead:
    return await service.get_request(request_id)


# Where app/api/v1/router.py includes this module's routers (#799).
ROUTER_ORDER: Final[int] = 1670

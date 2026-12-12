"""Bank facilities (BNK-05) — thin.

The trade-finance lines a bank sanctioned, the drawdowns against them and their repayment. Reads
need `finance:read`, writes `finance:write`. Versioned: PATCH and DELETE require `If-Match`; the
drawdown actions check it when sent; creates accept an `Idempotency-Key`.
"""

from __future__ import annotations

import uuid
from typing import Annotated, Final

from fastapi import APIRouter, Depends, Header, Query, Request, Response, status

from app.api.deps import get_bank_facility_service, get_idempotency_service, require
from app.api.screens import screens
from app.core.http import etag_for, parse_if_match
from app.core.permissions import Permission
from app.schemas.bank_facility import (
    BankFacilityCreate,
    BankFacilityRead,
    BankFacilityUpdate,
    DrawdownCreate,
    DrawdownRepay,
    FacilityKind,
)
from app.schemas.pagination import Page
from app.services.bank_facility_service import BankFacilityService
from app.services.idempotency_service import IdempotencyService

READ = [Depends(require(Permission.FINANCE_READ))]
WRITE = [Depends(require(Permission.FINANCE_WRITE))]
SCREENS = screens("BNK-05")
ITEM = "/{facility_id}"

Limit = Annotated[int | None, Query(ge=1, le=200)]
IfMatch = Annotated[str | None, Header()]
IdemKey = Annotated[str | None, Header()]
Service = Annotated[BankFacilityService, Depends(get_bank_facility_service)]

router = APIRouter(prefix="/bank-facilities", tags=["bank-facilities"])


def _optional(if_match: str | None) -> int | None:
    return parse_if_match(if_match) if if_match is not None else None


@router.get(
    "",
    response_model=Page[BankFacilityRead],
    dependencies=READ,
    summary="Bank facilities with their limit, drawn and available amounts, newest first",
    openapi_extra=SCREENS,
)
async def list_bank_facilities(
    service: Service,
    bank_id: Annotated[uuid.UUID | None, Query(description="Only this bank's facilities")] = None,
    kind: Annotated[FacilityKind | None, Query(description="Only this kind of facility")] = None,
    include_archived: Annotated[
        bool, Query(description="Include archived facilities (workspace admins only)")
    ] = False,
    cursor: str | None = None,
    limit: Limit = None,
) -> Page[BankFacilityRead]:
    return await service.list(
        bank_id=bank_id,
        kind=kind,
        include_archived=include_archived,
        cursor=cursor,
        limit=limit,
    )


@router.post(
    "",
    response_model=BankFacilityRead,
    status_code=status.HTTP_201_CREATED,
    dependencies=WRITE,
    summary="Record a facility a bank sanctioned",
    openapi_extra=SCREENS,
)
async def create_bank_facility(
    body: BankFacilityCreate,
    request: Request,
    response: Response,
    service: Service,
    idempotency: IdempotencyService = Depends(get_idempotency_service),
    idempotency_key: IdemKey = None,
) -> BankFacilityRead:
    """The bank must be a party with the role bank. `kind_label` is the workspace's country
    pack's name for the kind (India: "Packing credit")."""
    result = await idempotency.run(
        idempotency_key,
        method="POST",
        path=request.url.path,
        body=body,
        status=status.HTTP_201_CREATED,
        call=lambda: service.create(body),
        model=BankFacilityRead,
    )
    response.headers["ETag"] = etag_for(result.version)
    return result


@router.get(
    ITEM,
    response_model=BankFacilityRead,
    dependencies=READ,
    summary="A facility with its drawdowns",
    openapi_extra=SCREENS,
)
async def get_bank_facility(
    facility_id: uuid.UUID, response: Response, service: Service
) -> BankFacilityRead:
    result = await service.get(facility_id)
    response.headers["ETag"] = etag_for(result.version)
    return result


@router.patch(
    ITEM,
    response_model=BankFacilityRead,
    dependencies=WRITE,
    summary="Change a facility's limit, terms or notes",
    openapi_extra=SCREENS,
)
async def update_bank_facility(
    facility_id: uuid.UUID,
    body: BankFacilityUpdate,
    response: Response,
    service: Service,
    if_match: IfMatch = None,
) -> BankFacilityRead:
    """Only the fields sent change. The currency can't change once a drawdown exists."""
    result = await service.update(facility_id, body, expected_version=parse_if_match(if_match))
    response.headers["ETag"] = etag_for(result.version)
    return result


@router.delete(
    ITEM,
    status_code=status.HTTP_204_NO_CONTENT,
    dependencies=WRITE,
    summary="Archive a facility with no outstanding drawdowns",
    openapi_extra=SCREENS,
)
async def archive_bank_facility(
    facility_id: uuid.UUID, service: Service, if_match: IfMatch = None
) -> None:
    """409 `facility_has_outstanding` while a drawdown is outstanding or overdue."""
    await service.archive(facility_id, expected_version=parse_if_match(if_match))


@router.post(
    f"{ITEM}/drawdowns",
    response_model=BankFacilityRead,
    status_code=status.HTTP_201_CREATED,
    dependencies=WRITE,
    summary="Record money drawn against a facility",
    openapi_extra=SCREENS,
)
async def add_facility_drawdown(
    facility_id: uuid.UUID,
    body: DrawdownCreate,
    request: Request,
    response: Response,
    service: Service,
    idempotency: IdempotencyService = Depends(get_idempotency_service),
    idempotency_key: IdemKey = None,
    if_match: IfMatch = None,
) -> BankFacilityRead:
    """The due date defaults to the draw date plus the facility's tenor. Above what is available
    it is 422 `facility_limit_exceeded` unless `allow_excess` is true (audited); another currency
    is 422 `drawdown_currency_mismatch`. Answers with the facility."""
    expected = _optional(if_match)
    result = await idempotency.run(
        idempotency_key,
        method="POST",
        path=request.url.path,
        body=body,
        status=status.HTTP_201_CREATED,
        call=lambda: service.add_drawdown(facility_id, body, expected_version=expected),
        model=BankFacilityRead,
    )
    response.headers["ETag"] = etag_for(result.version)
    return result


@router.post(
    f"{ITEM}/drawdowns/{{drawdown_id}}/repay",
    response_model=BankFacilityRead,
    dependencies=WRITE,
    summary="Record a drawdown repaid",
    openapi_extra=SCREENS,
)
async def repay_facility_drawdown(
    facility_id: uuid.UUID,
    drawdown_id: uuid.UUID,
    body: DrawdownRepay,
    response: Response,
    service: Service,
    if_match: IfMatch = None,
) -> BankFacilityRead:
    """Restores the availability. A drawdown already repaid is 409 `drawdown_already_repaid`."""
    result = await service.repay(
        facility_id, drawdown_id, body, expected_version=_optional(if_match)
    )
    response.headers["ETag"] = etag_for(result.version)
    return result


# Where app/api/v1/router.py includes this module's routers (#799).
ROUTER_ORDER: Final[int] = 1280

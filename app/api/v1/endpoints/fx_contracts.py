"""Forward contracts (ADR 0373, FX-02) — thin.

Record only: nothing is booked with a bank. Reads need `finance:read`, writes `finance:write`.
"""

from __future__ import annotations

import uuid
from datetime import date
from typing import Annotated, Final

from fastapi import APIRouter, Depends, Header, Query, Request, Response, status

from app.api.deps import get_fx_contract_service, get_idempotency_service, require
from app.api.screens import screens
from app.core.fx_constants import FxContractStatus
from app.core.http import etag_for, parse_if_match
from app.core.permissions import Permission
from app.schemas.fx_contract import (
    FxContractCancel,
    FxContractCreate,
    FxContractRead,
    FxContractRollover,
    FxContractUpdate,
    FxContractUtilise,
    Reason,
)
from app.schemas.pagination import Page
from app.services.fx_contract_service import FxContractService
from app.services.idempotency_service import IdempotencyService

READ = [Depends(require(Permission.FINANCE_READ))]
WRITE = [Depends(require(Permission.FINANCE_WRITE))]
SCREENS = screens("FX-02")
ITEM = "/{fx_contract_id}"

Limit = Annotated[int | None, Query(ge=1, le=200)]
IfMatch = Annotated[str | None, Header()]
IdemKey = Annotated[str | None, Header()]
Service = Annotated[FxContractService, Depends(get_fx_contract_service)]

router = APIRouter(prefix="/fx-contracts", tags=["fx-contracts"])


@router.get(
    "",
    response_model=Page[FxContractRead],
    dependencies=READ,
    summary="Forward contracts, newest booking first",
    openapi_extra=SCREENS,
)
async def list_fx_contracts(
    service: Service,
    status_: Annotated[list[FxContractStatus] | None, Query(alias="status")] = None,
    base: Annotated[
        str | None, Query(min_length=3, max_length=3, description="Currency sold forward")
    ] = None,
    maturity_before: Annotated[
        date | None, Query(description="Only contracts maturing before this date")
    ] = None,
    include_archived: Annotated[
        bool, Query(description="Also list archived contracts (workspace admins).")
    ] = False,
    cursor: str | None = None,
    limit: Limit = None,
) -> Page[FxContractRead]:
    return await service.list(
        statuses=status_,
        base=base,
        maturity_before=maturity_before,
        include_archived=include_archived,
        cursor=cursor,
        limit=limit,
    )


@router.post(
    "",
    response_model=FxContractRead,
    status_code=status.HTTP_201_CREATED,
    dependencies=WRITE,
    summary="Record a forward contract booked with a bank",
    openapi_extra=SCREENS,
)
async def create_fx_contract(
    body: FxContractCreate,
    request: Request,
    response: Response,
    service: Service,
    idempotency: IdempotencyService = Depends(get_idempotency_service),
    idempotency_key: IdemKey = None,
) -> FxContractRead:
    """Records what finance booked; EximFlow never books anything with a bank."""
    result = await idempotency.run(
        idempotency_key,
        method="POST",
        path=request.url.path,
        body=body,
        status=status.HTTP_201_CREATED,
        call=lambda: service.create(body),
        model=FxContractRead,
    )
    response.headers["ETag"] = etag_for(result.version)
    return result


@router.get(
    ITEM,
    response_model=FxContractRead,
    dependencies=READ,
    summary="A forward contract with its utilisations and rollovers",
    openapi_extra=SCREENS,
)
async def get_fx_contract(
    fx_contract_id: uuid.UUID, response: Response, service: Service
) -> FxContractRead:
    result = await service.get(fx_contract_id)
    response.headers["ETag"] = etag_for(result.version)
    return result


@router.patch(
    ITEM,
    response_model=FxContractRead,
    dependencies=WRITE,
    summary="Edit a forward contract's notes, bank reference or bank party",
    openapi_extra=SCREENS,
)
async def update_fx_contract(
    fx_contract_id: uuid.UUID,
    body: FxContractUpdate,
    response: Response,
    service: Service,
    if_match: IfMatch = None,
) -> FxContractRead:
    result = await service.update(fx_contract_id, body, expected_version=parse_if_match(if_match))
    response.headers["ETag"] = etag_for(result.version)
    return result


@router.post(
    f"{ITEM}/cancel",
    response_model=FxContractRead,
    dependencies=WRITE,
    summary="Record a forward contract's cancellation at the day's spot rate",
    openapi_extra=SCREENS,
)
async def cancel_fx_contract(
    fx_contract_id: uuid.UUID,
    body: FxContractCancel,
    response: Response,
    service: Service,
    if_match: IfMatch = None,
) -> FxContractRead:
    """The gain or loss on the balance is (forward rate - spot rate) x balance, in the quote
    currency."""
    result = await service.cancel(fx_contract_id, body, expected_version=parse_if_match(if_match))
    response.headers["ETag"] = etag_for(result.version)
    return result


@router.post(
    f"{ITEM}/utilise",
    response_model=FxContractRead,
    dependencies=WRITE,
    summary="Record a receipt converted under a forward contract",
    openapi_extra=SCREENS,
)
async def utilise_fx_contract(
    fx_contract_id: uuid.UUID,
    body: FxContractUtilise,
    response: Response,
    service: Service,
    if_match: IfMatch = None,
) -> FxContractRead:
    """The gain or loss is (contract rate - spot rate) x amount in the quote currency. With a
    receipt, it must be in the contract's base currency and not over-used (ADR 0373)."""
    result = await service.utilise(fx_contract_id, body, expected_version=parse_if_match(if_match))
    response.headers["ETag"] = etag_for(result.version)
    return result


@router.post(
    f"{ITEM}/rollover",
    response_model=FxContractRead,
    dependencies=WRITE,
    summary="Roll a forward contract's balance over to a later date and rate",
    openapi_extra=SCREENS,
)
async def rollover_fx_contract(
    fx_contract_id: uuid.UUID,
    body: FxContractRollover,
    response: Response,
    service: Service,
    if_match: IfMatch = None,
) -> FxContractRead:
    result = await service.rollover(fx_contract_id, body, expected_version=parse_if_match(if_match))
    response.headers["ETag"] = etag_for(result.version)
    return result


@router.delete(
    f"{ITEM}/utilisations/{{utilisation_id}}",
    response_model=FxContractRead,
    dependencies=WRITE,
    summary="Undo a utilisation: balance and status return to what they were",
    openapi_extra=SCREENS,
)
async def undo_fx_contract_utilisation(
    fx_contract_id: uuid.UUID,
    utilisation_id: uuid.UUID,
    response: Response,
    service: Service,
    reason: Annotated[Reason, Query(description="Why the utilisation is taken back")],
    if_match: IfMatch = None,
) -> FxContractRead:
    result = await service.undo_utilisation(
        fx_contract_id,
        utilisation_id,
        reason=reason,
        expected_version=parse_if_match(if_match),
    )
    response.headers["ETag"] = etag_for(result.version)
    return result


@router.delete(
    ITEM,
    status_code=status.HTTP_204_NO_CONTENT,
    dependencies=WRITE,
    summary="Archive a booked forward contract with nothing utilised (cancel one in use)",
    openapi_extra=SCREENS,
)
async def archive_fx_contract(
    fx_contract_id: uuid.UUID, service: Service, if_match: IfMatch = None
) -> None:
    await service.archive(fx_contract_id, expected_version=parse_if_match(if_match))


# Where app/api/v1/router.py includes this module's routers (#799).
ROUTER_ORDER: Final[int] = 1050

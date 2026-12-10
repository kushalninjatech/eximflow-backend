"""Bank guarantees and standby LCs (#284) — thin.

Issued and received guarantees, the record each secures, reductions, claims, extension and
release. Reads need `finance:read`, writes `finance:write`. Versioned: PATCH, events and
transitions require `If-Match`; creates accept an `Idempotency-Key`.
"""

from __future__ import annotations

import uuid
from typing import Annotated, Final

from fastapi import APIRouter, Depends, Header, Query, Request, Response, status

from app.api.deps import get_bank_guarantee_service, get_idempotency_service, require
from app.api.screens import screens
from app.core.http import etag_for, parse_if_match
from app.core.permissions import Permission
from app.schemas.bank_guarantee import (
    BankGuaranteeCreate,
    BankGuaranteeRead,
    BankGuaranteeUpdate,
    GuaranteeDirection,
    GuaranteeEventCreate,
    GuaranteeStatus,
    GuaranteeTransitionBody,
)
from app.schemas.pagination import Page
from app.services.bank_guarantee_service import BankGuaranteeService
from app.services.idempotency_service import IdempotencyService

READ = [Depends(require(Permission.FINANCE_READ))]
WRITE = [Depends(require(Permission.FINANCE_WRITE))]
SCREENS = screens("BNK-06", "BNK-07")
ITEM = "/{guarantee_id}"

Limit = Annotated[int | None, Query(ge=1, le=200)]
IfMatch = Annotated[str | None, Header()]
IdemKey = Annotated[str | None, Header()]
Service = Annotated[BankGuaranteeService, Depends(get_bank_guarantee_service)]

router = APIRouter(prefix="/bank-guarantees", tags=["bank-guarantees"])


@router.get(
    "",
    response_model=Page[BankGuaranteeRead],
    dependencies=READ,
    summary="Bank guarantees and standby LCs, newest first",
    openapi_extra=SCREENS,
    operation_id="list_bank_guarantees",
)
async def list_bank_guarantees(
    service: Service,
    direction: Annotated[
        GuaranteeDirection | None, Query(description="Issued by our bank, or received")
    ] = None,
    status_: Annotated[
        GuaranteeStatus | None, Query(alias="status", description="Only this status")
    ] = None,
    expiring_within_days: Annotated[
        int | None,
        Query(
            ge=0,
            le=3650,
            description="Only guarantees in force that expire within this many days",
        ),
    ] = None,
    linked_record: Annotated[
        uuid.UUID | None,
        Query(description="Only guarantees securing this order, LC or customs record"),
    ] = None,
    cursor: str | None = None,
    limit: Limit = None,
) -> Page[BankGuaranteeRead]:
    return await service.list(
        direction=direction,
        status=status_,
        expiring_within_days=expiring_within_days,
        linked_record=linked_record,
        cursor=cursor,
        limit=limit,
    )


@router.post(
    "",
    response_model=BankGuaranteeRead,
    status_code=status.HTTP_201_CREATED,
    dependencies=WRITE,
    summary="Record a bank guarantee or standby LC",
    openapi_extra=SCREENS,
    operation_id="create_bank_guarantee",
)
async def create_bank_guarantee(
    body: BankGuaranteeCreate,
    request: Request,
    response: Response,
    service: Service,
    idempotency: IdempotencyService = Depends(get_idempotency_service),
    idempotency_key: IdemKey = None,
) -> BankGuaranteeRead:
    """Starts as a draft. The issuing bank must be a party with the role bank. At most one of
    `sales_order_id`, `purchase_order_id`, `lc_id` and `customs_declaration_id`: more than one,
    or one that doesn't exist, is 422 `linked_record_invalid`; a claim period before the issue
    date is 422 `claim_period_before_issue`."""
    result = await idempotency.run(
        idempotency_key,
        method="POST",
        path=request.url.path,
        body=body,
        status=status.HTTP_201_CREATED,
        call=lambda: service.create(body),
        model=BankGuaranteeRead,
    )
    response.headers["ETag"] = etag_for(result.version)
    return result


@router.get(
    ITEM,
    response_model=BankGuaranteeRead,
    dependencies=READ,
    summary="A bank guarantee with its events",
    openapi_extra=SCREENS,
    operation_id="get_bank_guarantee",
)
async def get_bank_guarantee(
    guarantee_id: uuid.UUID, response: Response, service: Service
) -> BankGuaranteeRead:
    result = await service.get(guarantee_id)
    response.headers["ETag"] = etag_for(result.version)
    return result


@router.patch(
    ITEM,
    response_model=BankGuaranteeRead,
    dependencies=WRITE,
    summary="Change a draft or active bank guarantee",
    openapi_extra=SCREENS,
    operation_id="update_bank_guarantee",
)
async def update_bank_guarantee(
    guarantee_id: uuid.UUID,
    body: BankGuaranteeUpdate,
    response: Response,
    service: Service,
    if_match: IfMatch = None,
) -> BankGuaranteeRead:
    """Only the fields sent change. Any other status is 409 `not_editable`; once active the
    amount, currency and issue date are fixed (record a reduction or an extension instead)."""
    result = await service.update(guarantee_id, body, expected_version=parse_if_match(if_match))
    response.headers["ETag"] = etag_for(result.version)
    return result


@router.post(
    f"{ITEM}/events",
    response_model=BankGuaranteeRead,
    status_code=status.HTTP_201_CREATED,
    dependencies=WRITE,
    summary="Record a reduction, claim, release or extension",
    openapi_extra=SCREENS,
    operation_id="add_bank_guarantee_event",
)
async def add_bank_guarantee_event(
    guarantee_id: uuid.UUID,
    body: GuaranteeEventCreate,
    response: Response,
    service: Service,
    if_match: IfMatch = None,
) -> BankGuaranteeRead:
    """A reduction's `amount` is the new, lower amount (422 `reduction_not_lower` otherwise); a
    claim needs an `amount` and a `result`, and a paid claim makes the guarantee `claimed`; an
    extension's `on_date` is the new expiry date. Answers with the guarantee."""
    result = await service.add_event(guarantee_id, body, expected_version=parse_if_match(if_match))
    response.headers["ETag"] = etag_for(result.version)
    return result


@router.post(
    f"{ITEM}/transitions",
    response_model=BankGuaranteeRead,
    dependencies=WRITE,
    summary="Activate, release or cancel a bank guarantee",
    openapi_extra=SCREENS,
    operation_id="transition_bank_guarantee",
)
async def transition_bank_guarantee(
    guarantee_id: uuid.UUID,
    body: GuaranteeTransitionBody,
    response: Response,
    service: Service,
    if_match: IfMatch = None,
) -> BankGuaranteeRead:
    """A move the status doesn't allow is 409 `transition_not_allowed`. Cancelling needs a
    reason."""
    result = await service.transition(guarantee_id, body, expected_version=parse_if_match(if_match))
    response.headers["ETag"] = etag_for(result.version)
    return result


# Where app/api/v1/router.py includes this module's routers (#799).
ROUTER_ORDER: Final[int] = 1440

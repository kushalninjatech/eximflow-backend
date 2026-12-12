"""Job work and subcontracting (BM-74, JW-01/JW-02; ADR 0414) — thin.

Reads need `trade:read`, writes `trade:write`. Edits and transitions need `If-Match`; issues,
receipts and bill links check it when it is sent (the order's row lock serialises them anyway).
"""

from __future__ import annotations

import uuid
from typing import Annotated, Final

from fastapi import APIRouter, Depends, Header, Query, Request, Response, status

from app.api.deps import get_idempotency_service, get_job_work_service, require
from app.api.screens import screens
from app.core.http import etag_for, parse_if_match
from app.core.order_constants import JobWorkStatus
from app.core.permissions import Permission
from app.schemas.job_work import (
    JobWorkBillLink,
    JobWorkIssueCreate,
    JobWorkOrderCreate,
    JobWorkOrderRead,
    JobWorkOrderUpdate,
    JobWorkReceiptCreate,
    JobWorkTransition,
)
from app.schemas.pagination import Page
from app.services.idempotency_service import IdempotencyService
from app.services.job_work_service import JobWorkService

READ = [Depends(require(Permission.TRADE_READ))]
WRITE = [Depends(require(Permission.TRADE_WRITE))]
LIST_SCREENS = screens("JW-01")
SCREENS = screens("JW-02")
ITEM = "/{order_id}"

IfMatch = Annotated[str | None, Header()]
IdemKey = Annotated[str | None, Header()]
Service = Annotated[JobWorkService, Depends(get_job_work_service)]

router = APIRouter(prefix="/job-work-orders", tags=["job-work"])


def _optional_version(if_match: str | None) -> int | None:
    return parse_if_match(if_match) if if_match and if_match.strip() else None


@router.get(
    "",
    response_model=Page[JobWorkOrderRead],
    dependencies=READ,
    summary="Job work orders, newest first",
    openapi_extra=LIST_SCREENS,
)
async def list_job_work_orders(
    service: Service,
    status_: Annotated[JobWorkStatus | None, Query(alias="status")] = None,
    job_worker_id: uuid.UUID | None = None,
    cursor: str | None = None,
    limit: Annotated[int | None, Query(ge=1, le=200)] = None,
) -> Page[JobWorkOrderRead]:
    return await service.list(
        status=status_, job_worker_id=job_worker_id, cursor=cursor, limit=limit
    )


@router.post(
    "",
    response_model=JobWorkOrderRead,
    status_code=status.HTTP_201_CREATED,
    dependencies=WRITE,
    summary="Create a job work order: the job worker, the process and the output expected",
    openapi_extra=SCREENS,
)
async def create_job_work_order(
    body: JobWorkOrderCreate,
    request: Request,
    response: Response,
    service: Service,
    idempotency: IdempotencyService = Depends(get_idempotency_service),
    idempotency_key: IdemKey = None,
) -> JobWorkOrderRead:
    result = await idempotency.run(
        idempotency_key,
        method="POST",
        path=request.url.path,
        body=body,
        status=status.HTTP_201_CREATED,
        call=lambda: service.create(body),
        model=JobWorkOrderRead,
    )
    response.headers["ETag"] = etag_for(result.version)
    return result


@router.get(
    ITEM,
    response_model=JobWorkOrderRead,
    dependencies=READ,
    summary="A job work order with its issues, receipts, material balance and bills",
    openapi_extra=SCREENS,
)
async def get_job_work_order(
    order_id: uuid.UUID, response: Response, service: Service
) -> JobWorkOrderRead:
    result = await service.get(order_id)
    response.headers["ETag"] = etag_for(result.version)
    return result


@router.patch(
    ITEM,
    response_model=JobWorkOrderRead,
    dependencies=WRITE,
    summary="Change a draft job work order's terms",
    openapi_extra=SCREENS,
)
async def update_job_work_order(
    order_id: uuid.UUID,
    body: JobWorkOrderUpdate,
    response: Response,
    service: Service,
    if_match: IfMatch = None,
) -> JobWorkOrderRead:
    result = await service.update(order_id, body, expected_version=parse_if_match(if_match))
    response.headers["ETag"] = etag_for(result.version)
    return result


@router.post(
    f"{ITEM}/issues",
    response_model=JobWorkOrderRead,
    status_code=status.HTTP_201_CREATED,
    dependencies=WRITE,
    summary="Send material to the job worker (from a lot: the stock leaves it)",
    openapi_extra=SCREENS,
)
async def add_job_work_issue(
    order_id: uuid.UUID,
    body: JobWorkIssueCreate,
    response: Response,
    service: Service,
    if_match: IfMatch = None,
) -> JobWorkOrderRead:
    result = await service.add_issue(order_id, body, expected_version=_optional_version(if_match))
    response.headers["ETag"] = etag_for(result.version)
    return result


@router.post(
    f"{ITEM}/receipts",
    response_model=JobWorkOrderRead,
    status_code=status.HTTP_201_CREATED,
    dependencies=WRITE,
    summary="Receive processed goods, scrap or returned material, settling the issues they used",
    openapi_extra=SCREENS,
)
async def add_job_work_receipt(
    order_id: uuid.UUID,
    body: JobWorkReceiptCreate,
    response: Response,
    service: Service,
    if_match: IfMatch = None,
) -> JobWorkOrderRead:
    result = await service.add_receipt(order_id, body, expected_version=_optional_version(if_match))
    response.headers["ETag"] = etag_for(result.version)
    return result


@router.post(
    f"{ITEM}/transitions",
    response_model=JobWorkOrderRead,
    dependencies=WRITE,
    summary="Move a job work order: in process, completed or cancelled (with a reason)",
    openapi_extra=SCREENS,
)
async def transition_job_work_order(
    order_id: uuid.UUID,
    body: JobWorkTransition,
    response: Response,
    service: Service,
    if_match: IfMatch = None,
) -> JobWorkOrderRead:
    result = await service.transition(order_id, body, expected_version=parse_if_match(if_match))
    response.headers["ETag"] = etag_for(result.version)
    return result


@router.post(
    f"{ITEM}/bills",
    response_model=JobWorkOrderRead,
    dependencies=WRITE,
    summary="Link the job worker's service bill to the order",
    openapi_extra=SCREENS,
)
async def link_job_work_bill(
    order_id: uuid.UUID,
    body: JobWorkBillLink,
    response: Response,
    service: Service,
    if_match: IfMatch = None,
) -> JobWorkOrderRead:
    result = await service.link_bill(order_id, body, expected_version=_optional_version(if_match))
    response.headers["ETag"] = etag_for(result.version)
    return result


@router.delete(
    f"{ITEM}/bills/{{vendor_bill_id}}",
    response_model=JobWorkOrderRead,
    dependencies=WRITE,
    summary="Unlink a bill from the order",
    openapi_extra=SCREENS,
)
async def unlink_job_work_bill(
    order_id: uuid.UUID,
    vendor_bill_id: uuid.UUID,
    response: Response,
    service: Service,
    if_match: IfMatch = None,
) -> JobWorkOrderRead:
    result = await service.unlink_bill(
        order_id, vendor_bill_id, expected_version=_optional_version(if_match)
    )
    response.headers["ETag"] = etag_for(result.version)
    return result


# Where app/api/v1/router.py includes this module's routers (#799).
ROUTER_ORDER: Final[int] = 1480

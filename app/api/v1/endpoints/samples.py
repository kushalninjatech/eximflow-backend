"""Samples (SMP-01..05; ADR 0137): request, prepare, dispatch with courier and tracking number,
record the buyer's feedback, convert to a quotation — thin.

Reading needs `trade:read`; writing `trade:write`. Costs are visible to roles that may see costs
(ADR 0025). Versioned records answer with an `ETag`; PATCH and DELETE require `If-Match`, actions
check it when sent; creates accept an `Idempotency-Key`.
"""

from __future__ import annotations

import uuid
from typing import Annotated, Final

from fastapi import APIRouter, Depends, Header, Query, Request, Response, status

from app.api.deps import get_idempotency_service, get_sample_service, require
from app.api.screens import screens
from app.core.http import etag_for, parse_if_match
from app.core.permissions import Permission
from app.core.sell_constants import SampleStatus
from app.schemas.pagination import Page
from app.schemas.sample import (
    SampleConversion,
    SampleConvert,
    SampleCreate,
    SampleDispatch,
    SampleFeedbackIn,
    SampleRead,
    SampleTransition,
    SampleUpdate,
)
from app.services.idempotency_service import IdempotencyService
from app.services.sample_service import SampleService

router = APIRouter(prefix="/samples", tags=["samples"])

READ = [Depends(require(Permission.TRADE_READ))]
WRITE = [Depends(require(Permission.TRADE_WRITE))]
Service = Annotated[SampleService, Depends(get_sample_service)]
IfMatch = Annotated[str | None, Header()]
IdemKey = Annotated[str | None, Header()]
ITEM = "/{sample_id}"


def _optional(if_match: str | None) -> int | None:
    return parse_if_match(if_match) if if_match is not None else None


@router.get(
    "",
    response_model=Page[SampleRead],
    dependencies=READ,
    summary="Samples, newest first",
    openapi_extra=screens("SMP-01"),
)
async def list_samples(
    service: Service,
    status_: Annotated[SampleStatus | None, Query(alias="status")] = None,
    customer_id: uuid.UUID | None = None,
    requirement_id: uuid.UUID | None = None,
    q: Annotated[str | None, Query(max_length=100, description="Reference or tracking number")] = (
        None
    ),
    include_archived: Annotated[
        bool, Query(description="Also list archived samples (workspace admins).")
    ] = False,
    cursor: str | None = None,
    limit: Annotated[int | None, Query(ge=1, le=200)] = None,
) -> Page[SampleRead]:
    return await service.list(
        status=status_,
        customer_id=customer_id,
        requirement_id=requirement_id,
        q=q,
        include_archived=include_archived,
        cursor=cursor,
        limit=limit,
    )


@router.post(
    "",
    response_model=SampleRead,
    status_code=status.HTTP_201_CREATED,
    dependencies=WRITE,
    summary="Request a sample for a buyer (from an enquiry or a party)",
    openapi_extra=screens("SMP-03"),
)
async def create_sample(
    body: SampleCreate,
    request: Request,
    response: Response,
    service: Service,
    idempotency: IdempotencyService = Depends(get_idempotency_service),
    idempotency_key: IdemKey = None,
) -> SampleRead:
    result = await idempotency.run(
        idempotency_key,
        method="POST",
        path=request.url.path,
        body=body,
        status=status.HTTP_201_CREATED,
        call=lambda: service.create(body),
        model=SampleRead,
    )
    response.headers["ETag"] = etag_for(result.version)
    return result


@router.get(
    ITEM,
    response_model=SampleRead,
    dependencies=READ,
    summary="A sample with its lines, dispatch, feedback and cost",
    openapi_extra=screens("SMP-02"),
)
async def get_sample(sample_id: uuid.UUID, response: Response, service: Service) -> SampleRead:
    result = await service.get(sample_id)
    response.headers["ETag"] = etag_for(result.version)
    return result


@router.patch(
    ITEM,
    response_model=SampleRead,
    dependencies=WRITE,
    summary="Edit a sample's request, lines, cost or feedback date",
    openapi_extra=screens("SMP-02"),
)
async def update_sample(
    sample_id: uuid.UUID,
    body: SampleUpdate,
    response: Response,
    service: Service,
    if_match: IfMatch = None,
) -> SampleRead:
    result = await service.update(sample_id, body, expected_version=parse_if_match(if_match))
    response.headers["ETag"] = etag_for(result.version)
    return result


@router.delete(
    ITEM,
    status_code=status.HTTP_204_NO_CONTENT,
    dependencies=WRITE,
    summary="Archive a sample still at requested (cancel one further along)",
    openapi_extra=screens("SMP-02"),
)
async def archive_sample(sample_id: uuid.UUID, service: Service, if_match: IfMatch = None) -> None:
    await service.archive(sample_id, expected_version=parse_if_match(if_match))


@router.post(
    f"{ITEM}/transitions",
    response_model=SampleRead,
    dependencies=WRITE,
    summary="Mark a sample prepared, back to requested, or cancelled (with a reason)",
    openapi_extra=screens("SMP-02"),
)
async def transition_sample(
    sample_id: uuid.UUID,
    body: SampleTransition,
    response: Response,
    service: Service,
    if_match: IfMatch = None,
) -> SampleRead:
    result = await service.transition(sample_id, body, expected_version=_optional(if_match))
    response.headers["ETag"] = etag_for(result.version)
    return result


@router.post(
    f"{ITEM}/dispatch",
    response_model=SampleRead,
    dependencies=WRITE,
    summary="Record the dispatch: courier, tracking number, date and when to ask for feedback",
    openapi_extra=screens("SMP-04"),
)
async def dispatch_sample(
    sample_id: uuid.UUID,
    body: SampleDispatch,
    response: Response,
    service: Service,
    if_match: IfMatch = None,
) -> SampleRead:
    """Schedules a reminder: if no feedback is recorded by the due date, a task on the sample asks
    whoever requested it to follow up with the buyer."""
    result = await service.dispatch(sample_id, body, expected_version=_optional(if_match))
    response.headers["ETag"] = etag_for(result.version)
    return result


@router.post(
    f"{ITEM}/feedback",
    response_model=SampleRead,
    dependencies=WRITE,
    summary="Record the buyer's feedback: approved or rejected, with notes",
    openapi_extra=screens("SMP-05"),
)
async def record_sample_feedback(
    sample_id: uuid.UUID,
    body: SampleFeedbackIn,
    response: Response,
    service: Service,
    if_match: IfMatch = None,
) -> SampleRead:
    result = await service.feedback(sample_id, body, expected_version=_optional(if_match))
    response.headers["ETag"] = etag_for(result.version)
    return result


@router.post(
    f"{ITEM}/convert-to-quotation",
    response_model=SampleConversion,
    status_code=status.HTTP_201_CREATED,
    dependencies=WRITE,
    summary="Draft a quotation from an approved sample",
    openapi_extra=screens("SMP-02", "QUO-02"),
)
async def convert_sample_to_quotation(
    sample_id: uuid.UUID,
    body: SampleConvert,
    response: Response,
    service: Service,
    if_match: IfMatch = None,
) -> SampleConversion:
    """The quotation is a draft priced as given (or left to price); the sample becomes
    `converted` and links to it."""
    result = await service.convert(sample_id, body, expected_version=_optional(if_match))
    response.headers["ETag"] = etag_for(result.sample.version)
    return result


# Where app/api/v1/router.py includes this module's routers (#799).
ROUTER_ORDER: Final[int] = 980

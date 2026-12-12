"""Presentations received under an import LC (LC-03f applicant mode; #350, ADR 0397 §9) — thin.

Finance records: reads need `finance:read`, writes `finance:write`. Versioned records answer with
an `ETag`; writes to an existing presentation take `If-Match`; the create accepts an
`Idempotency-Key`. People record what the bank told them; nothing here talks to a bank.
"""

from __future__ import annotations

import uuid
from typing import Annotated, Final

from fastapi import APIRouter, Depends, Header, Request, Response, status
from fastapi.responses import JSONResponse

from app.api.deps import (
    get_idempotency_service,
    get_lc_presentation_received_service,
    require,
)
from app.api.screens import screens
from app.core.http import etag_for, parse_if_match
from app.core.permissions import Permission
from app.schemas.lc_presentations_received import (
    LCPresentationCancelIn,
    LCPresentationDecideIn,
    LCPresentationPayableIn,
    LCPresentationReceivedCreate,
    LCPresentationReceivedRead,
    LCPresentationReceivedUpdate,
    LCPresentationUnderReview,
)
from app.services.idempotency_service import IdempotencyService
from app.services.lc_presentation_received_service import LCPresentationReceivedService

router = APIRouter(tags=["lc presentations received"])

READ = [Depends(require(Permission.FINANCE_READ))]
WRITE = [Depends(require(Permission.FINANCE_WRITE))]
Service = Annotated[LCPresentationReceivedService, Depends(get_lc_presentation_received_service)]
ON_LC = "/letters-of-credit/{letter_of_credit_id}/presentations-received"
ITEM = "/lc-presentations-received/{presentation_id}"
SCREENS = screens("LC-03f")


def _with_etag(response: Response, p: LCPresentationReceivedRead) -> LCPresentationReceivedRead:
    response.headers["ETag"] = etag_for(p.version)
    return p


@router.post(
    ON_LC,
    response_model=LCPresentationReceivedRead,
    status_code=status.HTTP_201_CREATED,
    dependencies=WRITE,
    openapi_extra=SCREENS,
    summary="Record a presentation received under an import LC",
)
async def create_lc_presentation_received(
    letter_of_credit_id: uuid.UUID,
    body: LCPresentationReceivedCreate,
    request: Request,
    response: Response,
    service: Service,
    idempotency: Annotated[IdempotencyService, Depends(get_idempotency_service)],
    idempotency_key: Annotated[str | None, Header()] = None,
) -> LCPresentationReceivedRead:
    """Our bank's notice that the supplier presented documents: reference, amount (in the LC's
    currency), documents, the discrepancies it lists and its decision deadline. 409
    `lc_not_applicant_or_not_open`, `presentation_reference_taken`; 422
    `presentation_currency_mismatch`."""
    p = await idempotency.run(
        idempotency_key,
        method="POST",
        path=request.url.path,
        body=body,
        status=status.HTTP_201_CREATED,
        call=lambda: service.create(letter_of_credit_id, body),
        model=LCPresentationReceivedRead,
    )
    return _with_etag(response, p)


@router.get(
    ON_LC,
    response_model=list[LCPresentationReceivedRead],
    dependencies=READ,
    openapi_extra=SCREENS,
    summary="List the presentations received under an LC",
)
async def list_lc_presentations_received(
    letter_of_credit_id: uuid.UUID, service: Service
) -> list[LCPresentationReceivedRead]:
    """Newest notice first."""
    return await service.list_for_lc(letter_of_credit_id)


@router.get(
    ITEM,
    response_model=LCPresentationReceivedRead,
    dependencies=READ,
    openapi_extra=SCREENS,
    summary="Get a presentation received",
)
async def get_lc_presentation_received(
    presentation_id: uuid.UUID, response: Response, service: Service
) -> LCPresentationReceivedRead:
    return _with_etag(response, await service.get(presentation_id))


@router.patch(
    ITEM,
    response_model=LCPresentationReceivedRead,
    dependencies=WRITE,
    openapi_extra=SCREENS,
    summary="Update a presentation received",
)
async def update_lc_presentation_received(
    presentation_id: uuid.UUID,
    body: LCPresentationReceivedUpdate,
    response: Response,
    service: Service,
    if_match: Annotated[str | None, Header()] = None,
) -> LCPresentationReceivedRead:
    """Only while `received` (409 `presentation_locked`); a new deadline moves the reminder."""
    p = await service.update(presentation_id, body, expected_version=parse_if_match(if_match))
    return _with_etag(response, p)


@router.post(
    f"{ITEM}/decide",
    response_model=LCPresentationReceivedRead,
    dependencies=WRITE,
    openapi_extra=SCREENS,
    responses={status.HTTP_202_ACCEPTED: {"model": LCPresentationUnderReview}},
    summary="Accept or refuse the documents of a presentation",
)
async def decide_lc_presentation_received(
    presentation_id: uuid.UUID,
    body: LCPresentationDecideIn,
    response: Response,
    service: Service,
    if_match: Annotated[str | None, Header()] = None,
) -> LCPresentationReceivedRead | JSONResponse:
    """`accept` of clean documents: 200 `accepted`. `accept` of discrepant documents: 202 with the
    `accept_lc_discrepancies` approval (never automatic; it commits payment). `refuse` needs a
    reason (422 `reason_required`). Only from `received` (409 `presentation_not_decidable`)."""
    result = await service.decide(presentation_id, body, expected_version=parse_if_match(if_match))
    if isinstance(result, LCPresentationUnderReview):
        return JSONResponse(
            status_code=status.HTTP_202_ACCEPTED,
            content=result.model_dump(mode="json"),
            headers={"ETag": etag_for(result.version)},
        )
    return _with_etag(response, result)


@router.post(
    f"{ITEM}/payable",
    response_model=LCPresentationReceivedRead,
    dependencies=WRITE,
    openapi_extra=SCREENS,
    summary="Make accepted documents payable",
)
async def set_lc_presentation_payable(
    presentation_id: uuid.UUID,
    body: LCPresentationPayableIn,
    response: Response,
    service: Service,
    if_match: Annotated[str | None, Header()] = None,
) -> LCPresentationReceivedRead:
    """Drafts a payment out to the LC's supplier for the amount on `due_date` and links it. 422
    `due_date_required`, `supplier_required`; 409 `presentation_not_payable`; the payment's own
    errors propagate unchanged."""
    p = await service.set_payable(presentation_id, body, expected_version=parse_if_match(if_match))
    return _with_etag(response, p)


@router.post(
    f"{ITEM}/cancel",
    response_model=LCPresentationReceivedRead,
    dependencies=WRITE,
    openapi_extra=SCREENS,
    summary="Cancel a wrongly recorded presentation",
)
async def cancel_lc_presentation_received(
    presentation_id: uuid.UUID,
    body: LCPresentationCancelIn,
    response: Response,
    service: Service,
    if_match: Annotated[str | None, Header()] = None,
) -> LCPresentationReceivedRead:
    """From `received` or `refused`, with a reason (409 `presentation_not_cancellable`)."""
    p = await service.cancel(presentation_id, body, expected_version=parse_if_match(if_match))
    return _with_etag(response, p)


# Where app/api/v1/router.py includes this module's routers (#799).
ROUTER_ORDER: Final[int] = 1610

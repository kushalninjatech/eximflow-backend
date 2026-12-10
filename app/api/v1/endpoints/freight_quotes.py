"""Freight quotes — thin endpoints. Quotes are our costs: every route needs cost access
(ADR 0025); writes also need `trade:write`. Messages to forwarders are drafts in Approvals."""

from __future__ import annotations

import uuid
from typing import Annotated, Final

from fastapi import APIRouter, Depends, Header, Query, Request, Response, status

from app.api.deps import (
    get_freight_quote_service,
    get_idempotency_service,
    require,
    require_ai,
    require_cost_access,
)
from app.api.screens import screens
from app.core.ai_features import AIFeature
from app.core.http import etag_for, parse_if_match
from app.core.permissions import Permission
from app.core.tracking_constants import FreightQuoteStatus
from app.schemas.freight import (
    BookingRequestResult,
    FreightCompareRequest,
    FreightComparison,
    FreightQuoteCreate,
    FreightQuotePage,
    FreightQuoteRead,
    FreightQuoteRequest,
    FreightReplyParse,
    FreightRequestResult,
    QuoteSelectionResult,
)
from app.services.freight_quote_service import FreightQuoteService, quote_filters
from app.services.idempotency_service import IdempotencyService

router = APIRouter(prefix="/freight-quotes", tags=["freight quotes"])

READ = [Depends(require(Permission.TRADE_READ)), Depends(require_cost_access)]
WRITE = [Depends(require(Permission.TRADE_WRITE)), Depends(require_cost_access)]

Service = Annotated[FreightQuoteService, Depends(get_freight_quote_service)]
IfMatch = Annotated[str | None, Header()]


@router.get("", response_model=FreightQuotePage, dependencies=READ, openapi_extra=screens("SHP-19"))
async def list_quotes(
    service: Service,
    shipment_id: uuid.UUID | None = None,
    origin: Annotated[str | None, Query(max_length=5)] = None,
    destination: Annotated[str | None, Query(max_length=5)] = None,
    equipment: Annotated[str | None, Query(max_length=4)] = None,
    quote_status: Annotated[FreightQuoteStatus | None, Query(alias="status")] = None,
    provider_party_id: uuid.UUID | None = None,
    cursor: str | None = None,
    limit: Annotated[int | None, Query(ge=1, le=200)] = None,
) -> FreightQuotePage:
    filters = quote_filters(
        shipment_id=shipment_id,
        origin=origin,
        destination=destination,
        equipment=equipment,
        status=quote_status,
        provider_party_id=provider_party_id,
    )
    return await service.list(filters, cursor=cursor, limit=limit)


@router.post(
    "",
    response_model=FreightQuoteRead,
    status_code=status.HTTP_201_CREATED,
    dependencies=WRITE,
    openapi_extra=screens("SHP-19"),
)
async def create_quote(
    body: FreightQuoteCreate,
    request: Request,
    response: Response,
    service: Service,
    idempotency: Annotated[IdempotencyService, Depends(get_idempotency_service)],
    idempotency_key: Annotated[str | None, Header()] = None,
) -> FreightQuoteRead:
    quote = await idempotency.run(
        idempotency_key,
        method="POST",
        path=request.url.path,
        body=body,
        status=status.HTTP_201_CREATED,
        call=lambda: service.create(body),
        model=FreightQuoteRead,
    )
    response.headers["ETag"] = etag_for(quote.version)
    return quote


@router.post(
    "/requests",
    response_model=FreightRequestResult,
    status_code=status.HTTP_201_CREATED,
    dependencies=WRITE,
    openapi_extra=screens("SHP-19"),
)
async def request_quotes(body: FreightQuoteRequest, service: Service) -> FreightRequestResult:
    return await service.request_quotes(body)


@router.post(
    "/compare", response_model=FreightComparison, dependencies=READ, openapi_extra=screens("SHP-19")
)
async def compare_quotes(body: FreightCompareRequest, service: Service) -> FreightComparison:
    return await service.compare(body)


@router.get(
    "/{freight_quote_id}",
    response_model=FreightQuoteRead,
    dependencies=READ,
    openapi_extra=screens("SHP-19"),
)
async def get_quote(
    freight_quote_id: uuid.UUID, response: Response, service: Service
) -> FreightQuoteRead:
    quote = await service.get(freight_quote_id)
    response.headers["ETag"] = etag_for(quote.version)
    return quote


@router.put(
    "/{freight_quote_id}",
    response_model=FreightQuoteRead,
    dependencies=WRITE,
    openapi_extra=screens("SHP-19"),
)
async def replace_quote(
    freight_quote_id: uuid.UUID,
    body: FreightQuoteCreate,
    response: Response,
    service: Service,
    if_match: IfMatch = None,
) -> FreightQuoteRead:
    quote = await service.replace(freight_quote_id, body, expected_version=parse_if_match(if_match))
    response.headers["ETag"] = etag_for(quote.version)
    return quote


@router.post(
    "/{freight_quote_id}/confirm",
    response_model=FreightQuoteRead,
    dependencies=WRITE,
    openapi_extra=screens("SHP-19"),
)
async def confirm_quote(
    freight_quote_id: uuid.UUID, response: Response, service: Service, if_match: IfMatch = None
) -> FreightQuoteRead:
    quote = await service.confirm(freight_quote_id, expected_version=parse_if_match(if_match))
    response.headers["ETag"] = etag_for(quote.version)
    return quote


@router.post(
    "/{freight_quote_id}/parse-reply",
    response_model=FreightQuoteRead,
    dependencies=[*WRITE, Depends(require_ai(AIFeature.FREIGHT_QUOTES))],
    openapi_extra=screens("SHP-19"),
)
async def parse_reply(
    freight_quote_id: uuid.UUID, body: FreightReplyParse, response: Response, service: Service
) -> FreightQuoteRead:
    """Read a forwarder's reply into the quote (AI). The manual twin is `PUT /freight-quotes/{id}`."""
    quote = await service.parse_reply(freight_quote_id, body.message_id)
    response.headers["ETag"] = etag_for(quote.version)
    return quote


@router.post(
    "/{freight_quote_id}/select",
    response_model=QuoteSelectionResult,
    status_code=status.HTTP_201_CREATED,
    dependencies=WRITE,
    openapi_extra=screens("SHP-19"),
)
async def select_quote(
    freight_quote_id: uuid.UUID, response: Response, service: Service, if_match: IfMatch = None
) -> QuoteSelectionResult:
    """Choose this quote: a decision with its landed cost waits in Approvals; once approved the
    quote is marked chosen and the booking request is drafted (ADR 0063)."""
    result = await service.propose_selection(
        freight_quote_id,
        expected_version=parse_if_match(if_match) if if_match is not None else None,
    )
    response.headers["ETag"] = etag_for(result.quote.version)
    return result


@router.post(
    "/{freight_quote_id}/request-booking",
    response_model=BookingRequestResult,
    status_code=status.HTTP_201_CREATED,
    dependencies=WRITE,
    openapi_extra=screens("SHP-19"),
)
async def request_booking(
    freight_quote_id: uuid.UUID, response: Response, service: Service, if_match: IfMatch = None
) -> BookingRequestResult:
    result = await service.booking_request(
        freight_quote_id,
        expected_version=parse_if_match(if_match) if if_match is not None else None,
    )
    response.headers["ETag"] = etag_for(result.quote.version)
    return result


# Where app/api/v1/router.py includes this module's routers (#799).
ROUTER_ORDER: Final[int] = 350

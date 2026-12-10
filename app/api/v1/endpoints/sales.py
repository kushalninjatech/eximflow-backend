"""Sales endpoints of C1 — thin (ADRs 0086-0089): the pipeline, cost sheets and the costing
calculator, quotation versions, margin approval and buyer responses, sales-order amendments and
versions, line cancellation, fulfilment and the documents an order requires.

Cost sheets and the calculator show costs and margins: only roles that may see costs (finance,
or anyone who writes trade data) use them (ADR 0025). Writes to an existing record accept
`If-Match`; amending requires it, like PATCH.
"""

from __future__ import annotations

import uuid
from datetime import date
from typing import Annotated, Final

from fastapi import APIRouter, Depends, Header, Query, Request, Response, status

from app.api.deps import (
    get_cost_sheet_service,
    get_idempotency_service,
    get_pipeline_service,
    get_quotation_service,
    get_sales_order_service,
    require,
    require_any,
    require_field,
)
from app.api.screens import screens
from app.core.access_policy import FieldClass, SensitiveResource
from app.core.http import etag_for, parse_if_match
from app.core.permissions import Permission
from app.core.rules_constants import TransportMode
from app.schemas.orders import QuotationDetail, SalesOrderAmend, SalesOrderDetail
from app.schemas.sales import (
    CostingRequest,
    CostingResultRead,
    CostSheetPut,
    CostSheetRead,
    Fulfilment,
    IncentiveRatesPreview,
    LineCancelRequest,
    MarginApprovalRequest,
    OrderRequirements,
    Pipeline,
    QuotationResponseCreate,
    QuotationResponseRead,
    QuotationVersions,
    SalesOrderVersions,
)
from app.services.cost_sheet_service import CostSheetService
from app.services.idempotency_service import IdempotencyService
from app.services.pipeline_service import PipelineService
from app.services.quotation_service import QuotationService
from app.services.sales_order_service import SalesOrderService

router = APIRouter(prefix="/orders", tags=["orders"])
costing_router = APIRouter(prefix="/costing", tags=["costing"])

READ = [Depends(require(Permission.TRADE_READ))]
WRITE = [Depends(require(Permission.TRADE_WRITE))]
# Who may see costs and margins (the caller's field policy, ADR 0025 and 0145).
COSTS = [
    Depends(require_field(FieldClass.COST, SensitiveResource.COST_SHEET)),
    Depends(require_field(FieldClass.MARGIN, SensitiveResource.COST_SHEET)),
]
# Asking for, approving or rejecting a margin approval; the service checks which.
MARGIN = [Depends(require_any(Permission.TRADE_WRITE, Permission.APPROVALS_DECIDE))]

IfMatch = Annotated[str | None, Header()]
IdemKey = Annotated[str | None, Header()]


def _optional_version(if_match: str | None) -> int | None:
    return parse_if_match(if_match) if if_match is not None else None


# ---------------------------------------------------------------- pipeline (SAL-01)


@router.get(
    "/pipeline",
    response_model=Pipeline,
    dependencies=READ,
    summary="Enquiries, quotations and orders by stage, with values in the base currency",
    openapi_extra=screens("SAL-01"),
)
async def get_sales_pipeline(
    customer_id: uuid.UUID | None = None,
    include_closed: bool = False,
    service: PipelineService = Depends(get_pipeline_service),
) -> Pipeline:
    return await service.pipeline(customer_id=customer_id, include_closed=include_closed)


# ---------------------------------------------------------------- costing (QUO-03)


@costing_router.post(
    "/calculate",
    response_model=CostingResultRead,
    dependencies=COSTS,
    summary="Price the Incoterms ladder (EXW to DDP) or solve the margin from a target price",
    openapi_extra=screens("QUO-03"),
)
async def calculate_costing(
    body: CostingRequest, service: CostSheetService = Depends(get_cost_sheet_service)
) -> CostingResultRead:
    """Stateless: nothing is stored. Rates missing from the request come from the workspace's
    recorded FX rates (dated in the answer)."""
    return await service.calculate(body)


@router.get(
    "/quotations/{quotation_id}/cost-sheet",
    response_model=CostSheetRead,
    dependencies=COSTS,
    summary="A quotation's cost sheet",
    openapi_extra=screens("QUO-03"),
)
async def get_cost_sheet(
    quotation_id: uuid.UUID,
    response: Response,
    service: CostSheetService = Depends(get_cost_sheet_service),
) -> CostSheetRead:
    """Before the first save, `exists` is false, the version is 0 and the lines are prefilled
    from the quotation."""
    result = await service.get_sheet(quotation_id)
    response.headers["ETag"] = etag_for(result.version)
    return result


@router.put(
    "/quotations/{quotation_id}/cost-sheet",
    response_model=CostSheetRead,
    dependencies=WRITE,
    summary="Save a quotation's cost sheet (and optionally apply its prices)",
    openapi_extra=screens("QUO-03"),
)
async def put_cost_sheet(
    quotation_id: uuid.UUID,
    body: CostSheetPut,
    response: Response,
    if_match: IfMatch = None,
    service: CostSheetService = Depends(get_cost_sheet_service),
) -> CostSheetRead:
    """`If-Match` is the sheet's ETag (`W/"0"` before the first save)."""
    result = await service.put_sheet(quotation_id, body, expected_version=parse_if_match(if_match))
    response.headers["ETag"] = etag_for(result.version)
    return result


@router.get(
    "/quotations/{quotation_id}/incentive-rates",
    response_model=IncentiveRatesPreview,
    dependencies=COSTS,
    summary="Export incentive and refund rates the country pack notifies for each line",
    openapi_extra=screens("QUO-03"),
)
async def list_quotation_incentive_rates(
    quotation_id: uuid.UUID,
    on: date | None = None,
    destination: Annotated[str | None, Query(pattern=r"^[A-Za-z]{2}$")] = None,
    service: CostSheetService = Depends(get_cost_sheet_service),
) -> IncentiveRatesPreview:
    """Per line and programme: the rate in force on `on` (default today) for the line's export
    tariff code and the destination (default the buyer's country), with its source, effective
    dates and `verified` flag. A cost sheet takes them with `source: pack`; unverified rates are
    applied only when a person confirms them."""
    return await service.incentive_rates(
        quotation_id, on=on, destination=destination.upper() if destination else None
    )


# ---------------------------------------------------------------- quotations (QUO-05/07/08)


@router.get(
    "/quotations/{quotation_id}/versions",
    response_model=QuotationVersions,
    dependencies=READ,
    summary="Every revision of a quotation, oldest first",
    openapi_extra=screens("QUO-05"),
)
async def list_quotation_versions(
    quotation_id: uuid.UUID, service: QuotationService = Depends(get_quotation_service)
) -> QuotationVersions:
    return await service.versions(quotation_id)


@router.post(
    "/quotations/{quotation_id}/margin-approval",
    response_model=QuotationDetail,
    dependencies=MARGIN,
    summary="Request, approve or reject a margin below the workspace floor",
    openapi_extra=screens("QUO-07"),
)
async def decide_margin_approval(
    quotation_id: uuid.UUID,
    body: MarginApprovalRequest,
    response: Response,
    if_match: IfMatch = None,
    service: QuotationService = Depends(get_quotation_service),
) -> QuotationDetail:
    """`requested` by whoever prepares the quotation; `approved` / `rejected` by an approver whose
    approval limit covers the quotation's total (owners always), never the person who prepared
    or requested it. A quotation below the floor can't be sent or accepted until approved."""
    result = await service.decide_margin(
        quotation_id, body, expected_version=_optional_version(if_match)
    )
    response.headers["ETag"] = etag_for(result.version)
    return result


@router.post(
    "/quotations/{quotation_id}/responses",
    response_model=QuotationResponseRead,
    status_code=status.HTTP_201_CREATED,
    dependencies=WRITE,
    summary="Record the buyer's response per line: accepted, rejected or a counter-offer",
    openapi_extra=screens("QUO-08"),
)
async def record_quotation_response(
    quotation_id: uuid.UUID,
    body: QuotationResponseCreate,
    request: Request,
    idempotency_key: IdemKey = None,
    service: QuotationService = Depends(get_quotation_service),
    idempotency: IdempotencyService = Depends(get_idempotency_service),
) -> QuotationResponseRead:
    return await idempotency.run(
        idempotency_key,
        method="POST",
        path=request.url.path,
        body=body,
        status=status.HTTP_201_CREATED,
        call=lambda: service.record_response(quotation_id, body),
        model=QuotationResponseRead,
    )


# ---------------------------------------------------------------- sales orders (SO-02/04/05)


@router.post(
    "/sales-orders/{sales_order_id}/amend",
    response_model=SalesOrderDetail,
    dependencies=WRITE,
    summary="Amend an agreed sales order with a reason (a new version)",
    openapi_extra=screens("SO-04", "SO-02g"),
)
async def amend_sales_order(
    sales_order_id: uuid.UUID,
    body: SalesOrderAmend,
    response: Response,
    if_match: IfMatch = None,
    service: SalesOrderService = Depends(get_sales_order_service),
) -> SalesOrderDetail:
    result = await service.amend(sales_order_id, body, expected_version=parse_if_match(if_match))
    response.headers["ETag"] = etag_for(result.version)
    return result


@router.get(
    "/sales-orders/{sales_order_id}/versions",
    response_model=SalesOrderVersions,
    dependencies=READ,
    summary="A sales order's versions: the original and every amendment",
    openapi_extra=screens("SO-04", "SO-02g"),
)
async def list_sales_order_versions(
    sales_order_id: uuid.UUID, service: SalesOrderService = Depends(get_sales_order_service)
) -> SalesOrderVersions:
    return await service.versions(sales_order_id)


@router.post(
    "/sales-orders/{sales_order_id}/lines/{line_id}/cancel",
    response_model=SalesOrderDetail,
    dependencies=WRITE,
    summary="Cancel part of a line, or short-close its open balance",
    openapi_extra=screens("SO-05"),
)
async def cancel_sales_order_line(
    sales_order_id: uuid.UUID,
    line_id: uuid.UUID,
    body: LineCancelRequest,
    response: Response,
    if_match: IfMatch = None,
    service: SalesOrderService = Depends(get_sales_order_service),
) -> SalesOrderDetail:
    result = await service.cancel_line(
        sales_order_id, line_id, body, expected_version=_optional_version(if_match)
    )
    response.headers["ETag"] = etag_for(result.version)
    return result


@router.get(
    "/sales-orders/{sales_order_id}/fulfilment",
    response_model=Fulfilment,
    dependencies=READ,
    summary="Ordered, cancelled, shipped and balance per line",
    openapi_extra=screens("SO-02b", "RPT-03"),
)
async def get_sales_order_fulfilment(
    sales_order_id: uuid.UUID, service: SalesOrderService = Depends(get_sales_order_service)
) -> Fulfilment:
    return await service.fulfilment(sales_order_id)


@router.get(
    "/sales-orders/{sales_order_id}/requirements",
    response_model=OrderRequirements,
    dependencies=READ,
    summary="Documents the rule packs require for this order",
    openapi_extra=screens("SO-02c"),
)
async def get_sales_order_requirements(
    sales_order_id: uuid.UUID,
    mode: TransportMode = TransportMode.SEA,
    service: SalesOrderService = Depends(get_sales_order_service),
) -> OrderRequirements:
    return await service.requirements(sales_order_id, mode=mode)


# Where app/api/v1/router.py includes this module's routers (#799).
ROUTER_ORDER: Final[int] = 390
EXTRA_ROUTERS: Final[tuple[tuple[int, APIRouter], ...]] = ((400, costing_router),)

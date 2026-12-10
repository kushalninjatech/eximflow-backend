"""Quality checks and the reading of a supplier's certificate of analysis (QC-01, QC-02;
ADR 0135) — thin. The certificate of analysis we issue is generated through the document engine
(`POST /documents/generate {type: COA, inspection_id}`)."""

from __future__ import annotations

import uuid
from datetime import date
from typing import Annotated, Final

from fastapi import APIRouter, Depends, Header, Query, Request, Response, status

from app.api.deps import (
    get_idempotency_service,
    get_inspection_service,
    get_supplier_coa_service,
    require,
    require_ai,
)
from app.api.screens import screens
from app.core.ai_features import AIFeature
from app.core.http import etag_for, parse_if_match
from app.core.permissions import Permission
from app.core.quality_constants import InspectionOutcome, InspectionStatus
from app.schemas.quality import (
    CoaReadResult,
    InspectionCreate,
    InspectionFilters,
    InspectionPage,
    InspectionRead,
    InspectionUpdate,
)
from app.services.idempotency_service import IdempotencyService
from app.services.inspection_service import InspectionService
from app.services.supplier_coa_service import SupplierCoaService

router = APIRouter(prefix="/inspections", tags=["inspections"])

READ = [Depends(require(Permission.TRADE_READ))]
WRITE = [Depends(require(Permission.TRADE_WRITE))]

Service = Annotated[InspectionService, Depends(get_inspection_service)]


@router.get(
    "",
    response_model=InspectionPage,
    dependencies=READ,
    summary="Quality checks, newest first, by status, outcome, product or linked record",
    openapi_extra=screens("QC-01"),
)
async def list_inspections(
    service: Service,
    inspection_status: Annotated[InspectionStatus | None, Query(alias="status")] = None,
    outcome: InspectionOutcome | None = None,
    product_id: uuid.UUID | None = None,
    spec_id: uuid.UUID | None = None,
    purchase_order_id: uuid.UUID | None = None,
    shipment_id: uuid.UUID | None = None,
    lot_id: uuid.UUID | None = None,
    goods_receipt_id: uuid.UUID | None = None,
    inspected_from: date | None = None,
    inspected_to: date | None = None,
    q: Annotated[str | None, Query(max_length=100, description="Number or batch.")] = None,
    cursor: str | None = None,
    limit: Annotated[int | None, Query(ge=1, le=200)] = None,
) -> InspectionPage:
    return await service.list(
        InspectionFilters(
            status=inspection_status.value if inspection_status else None,
            outcome=outcome.value if outcome else None,
            product_id=product_id,
            spec_id=spec_id,
            purchase_order_id=purchase_order_id,
            shipment_id=shipment_id,
            lot_id=lot_id,
            goods_receipt_id=goods_receipt_id,
            inspected_from=inspected_from,
            inspected_to=inspected_to,
            q=q,
        ),
        cursor=cursor,
        limit=limit,
    )


@router.post(
    "",
    response_model=InspectionRead,
    status_code=status.HTTP_201_CREATED,
    dependencies=WRITE,
    summary="Record a quality check against a spec version, with its results",
    openapi_extra=screens("QC-01"),
)
async def create_inspection(
    body: InspectionCreate,
    request: Request,
    response: Response,
    service: Service,
    idempotency_key: Annotated[str | None, Header()] = None,
    idempotency: IdempotencyService = Depends(get_idempotency_service),
) -> InspectionRead:
    inspection = await idempotency.run(
        idempotency_key,
        method="POST",
        path=request.url.path,
        body=body,
        status=status.HTTP_201_CREATED,
        call=lambda: service.create(body),
        model=InspectionRead,
    )
    response.headers["ETag"] = etag_for(inspection.version)
    return inspection


@router.get(
    "/{inspection_id}",
    response_model=InspectionRead,
    dependencies=READ,
    summary="One quality check: spec vs results per parameter, outcome, certificate",
    openapi_extra=screens("QC-01", "QC-02"),
)
async def get_inspection(
    inspection_id: uuid.UUID, response: Response, service: Service
) -> InspectionRead:
    inspection = await service.get(inspection_id)
    response.headers["ETag"] = etag_for(inspection.version)
    return inspection


@router.patch(
    "/{inspection_id}",
    response_model=InspectionRead,
    dependencies=WRITE,
    summary="Enter results, confirm AI-read values, complete, cancel or decide on the goods",
    openapi_extra=screens("QC-01", "QC-02"),
)
async def update_inspection(
    inspection_id: uuid.UUID,
    body: InspectionUpdate,
    response: Response,
    service: Service,
    if_match: Annotated[str | None, Header()] = None,
) -> InspectionRead:
    inspection = await service.update(
        inspection_id, body, expected_version=parse_if_match(if_match)
    )
    response.headers["ETag"] = etag_for(inspection.version)
    return inspection


@router.post(
    "/{inspection_id}/read-coa",
    response_model=CoaReadResult,
    dependencies=[*WRITE, Depends(require_ai(AIFeature.DOCUMENT_READING))],
    summary="Read the attached supplier certificate of analysis with AI (results need review)",
    description=(
        "Manual twin: type the results in `PATCH /inspections/{inspection_id}`. Every value "
        "carries its evidence on the document's fields and waits for a person."
    ),
    openapi_extra=screens("QC-01", "QC-02"),
)
async def read_supplier_coa(
    inspection_id: uuid.UUID,
    response: Response,
    service: Annotated[SupplierCoaService, Depends(get_supplier_coa_service)],
) -> CoaReadResult:
    result = await service.read(inspection_id)
    response.headers["ETag"] = etag_for(result.inspection.version)
    return result


# Where app/api/v1/router.py includes this module's routers (#799).
ROUTER_ORDER: Final[int] = 220

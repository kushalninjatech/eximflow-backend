"""Document reading (re-run, run status with per-field signals), auto-accept thresholds per field
type (admins), and running the Document check for a shipment now — thin."""

from __future__ import annotations

import uuid
from typing import Annotated, Final

from fastapi import APIRouter, Depends, Header, Path, Response, status

from app.api.deps import (
    get_check_workflow_service,
    get_extraction_service,
    get_tenant_context,
    require,
    require_ai,
)
from app.api.screens import screens
from app.core.ai_features import AIFeature
from app.core.http import etag_for, parse_if_match
from app.core.permissions import Permission
from app.core.rules_constants import CheckRunTrigger
from app.core.tenancy import TenantContext
from app.schemas.extraction import (
    CalibrationRequest,
    CalibrationResult,
    CheckWorkflowRead,
    ExtractionRunRead,
    ThresholdRead,
    ThresholdSet,
)
from app.services.check_workflow_service import CheckWorkflowService
from app.services.extraction_service import ExtractionService

router = APIRouter(tags=["document reading"])

READ = [Depends(require(Permission.TRADE_READ))]
WRITE_DOCUMENTS = [Depends(require(Permission.DOCUMENTS_WRITE))]
WRITE_TRADE = [Depends(require(Permission.TRADE_WRITE))]
MANAGE = [Depends(require(Permission.SETTINGS_MANAGE))]

Service = Annotated[ExtractionService, Depends(get_extraction_service)]
FieldKeyPath = Annotated[str, Path(pattern=r"^[a-z][a-z0-9_]*(\.[a-z0-9_]+)*$", max_length=80)]


@router.post(
    "/documents/{document_id}/extract",
    response_model=ExtractionRunRead,
    status_code=status.HTTP_202_ACCEPTED,
    dependencies=[*WRITE_DOCUMENTS, Depends(require_ai(AIFeature.DOCUMENT_READING))],
    openapi_extra=screens("DOC-13"),
)
async def extract_document(document_id: uuid.UUID, service: Service) -> ExtractionRunRead:
    """Queue AI reading of the document again (fields a person confirmed are kept)."""
    return await service.request(document_id)


@router.get(
    "/documents/{document_id}/extraction",
    response_model=ExtractionRunRead,
    dependencies=READ,
    openapi_extra=screens("DOC-13"),
)
async def get_extraction(document_id: uuid.UUID, service: Service) -> ExtractionRunRead:
    """The latest AI reading of the document: its status and every field's signals."""
    return await service.latest(document_id)


@router.get(
    "/extraction/thresholds",
    response_model=list[ThresholdRead],
    dependencies=MANAGE,
    openapi_extra=screens("DOC-13"),
)
async def list_thresholds(service: Service) -> list[ThresholdRead]:
    return await service.list_thresholds()


@router.put(
    "/extraction/thresholds/{field_key}",
    response_model=ThresholdRead,
    dependencies=MANAGE,
    openapi_extra=screens("DOC-13"),
)
async def set_threshold(
    field_key: FieldKeyPath,
    body: ThresholdSet,
    response: Response,
    service: Service,
    if_match: Annotated[str | None, Header()] = None,
) -> ThresholdRead:
    expected = parse_if_match(if_match) if if_match else None
    threshold = await service.set_threshold(field_key, body, expected_version=expected)
    response.headers["ETag"] = etag_for(threshold.version)
    return threshold


@router.delete(
    "/extraction/thresholds/{field_key}",
    status_code=status.HTTP_204_NO_CONTENT,
    dependencies=MANAGE,
    openapi_extra=screens("DOC-13"),
)
async def delete_threshold(field_key: FieldKeyPath, service: Service) -> Response:
    await service.delete_threshold(field_key)
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.post(
    "/extraction/thresholds/calibrate",
    response_model=CalibrationResult,
    dependencies=MANAGE,
    openapi_extra=screens("DOC-13"),
)
async def calibrate_thresholds(body: CalibrationRequest, service: Service) -> CalibrationResult:
    return await service.calibrate(body)


@router.post(
    "/shipments/{shipment_id}/ai-check",
    response_model=CheckWorkflowRead,
    dependencies=[*WRITE_TRADE, Depends(require_ai(AIFeature.DOCUMENT_CHECK))],
    openapi_extra=screens("DOC-13"),
)
async def ai_check_shipment(
    shipment_id: uuid.UUID,
    service: Annotated[CheckWorkflowService, Depends(get_check_workflow_service)],
    ctx: Annotated[TenantContext, Depends(get_tenant_context)],
) -> CheckWorkflowRead:
    """Run the Document check with its AI review now: deterministic checks, AI analysis of name
    and address differences, and correction requests drafted into Approvals. The manual twin is
    `POST /shipments/{id}/check-runs` plus `POST /discrepancies/{id}/request-correction`."""
    return await service.run(ctx, shipment_id, trigger=CheckRunTrigger.MANUAL)


# Where app/api/v1/router.py includes this module's routers (#799).
ROUTER_ORDER: Final[int] = 310

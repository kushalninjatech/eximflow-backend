"""Export controls (ADR 0284): a product's classifications per control-list regime (PRD-14), the
export licence register (ECL-01, ECL-02) and end-user statements — thin."""

from __future__ import annotations

import uuid
from datetime import date
from typing import Annotated, Final

from fastapi import APIRouter, Depends, Header, Query, Request, Response, status

from app.api.deps import (
    get_export_control_classification_service,
    get_export_licence_service,
    get_idempotency_service,
    require,
)
from app.api.screens import screens
from app.core.http import etag_for, parse_if_match
from app.core.permissions import Permission
from app.schemas.export_controls import EndUserStatementRead
from app.services.export_controls import (
    ClassificationCreate,
    ClassificationList,
    ClassificationUpdate,
    EndUserStatementCreate,
    EndUserStatementList,
    ExportClassificationRead,
    ExportLicenceCreate,
    ExportLicencePage,
    ExportLicenceRead,
    ExportLicenceUpdate,
)
from app.services.export_controls.classification_service import (
    ExportControlClassificationService,
)
from app.services.export_controls.licence_service import ExportLicenceService
from app.services.idempotency_service import IdempotencyService

products_router = APIRouter(prefix="/products", tags=["products"])
router = APIRouter(prefix="/export-licences", tags=["export-licences"])

MASTER_READ = [Depends(require(Permission.MASTER_READ))]
MASTER_WRITE = [Depends(require(Permission.MASTER_WRITE))]
TRADE_READ = [Depends(require(Permission.TRADE_READ))]
TRADE_WRITE = [Depends(require(Permission.TRADE_WRITE))]

Classifications = Annotated[
    ExportControlClassificationService, Depends(get_export_control_classification_service)
]
Licences = Annotated[ExportLicenceService, Depends(get_export_licence_service)]
Idempotency = Annotated[IdempotencyService, Depends(get_idempotency_service)]
IncludeArchived = Annotated[
    bool, Query(description="Also list archived records (workspace admins).")
]

# ---------------------------------------------------------------- classifications (PRD-14)


@products_router.get(
    "/{product_id}/export-controls",
    response_model=ClassificationList,
    dependencies=MASTER_READ,
    summary="The product's export-control classifications, one per regime",
    openapi_extra=screens("PRD-14"),
)
async def list_product_export_controls(
    product_id: uuid.UUID,
    service: Classifications,
    review_due: Annotated[
        bool,
        Query(description="Only classifications to review within 30 days (or overdue)."),
    ] = False,
    include_archived: IncludeArchived = False,
) -> ClassificationList:
    return await service.list(product_id, review_due=review_due, include_archived=include_archived)


@products_router.post(
    "/{product_id}/export-controls",
    response_model=ExportClassificationRead,
    status_code=status.HTTP_201_CREATED,
    dependencies=MASTER_WRITE,
    summary="Classify the product under a regime of the workspace's packs (or not listed)",
    description=(
        "422 `export_control_regime_unknown` when no pack the workspace works with states the "
        "regime; 422 `export_control_code_invalid` when the code doesn't have the list's shape, "
        "or a not-listed product has a code; 409 `classification_exists` when the product "
        "already has a live classification under the regime."
    ),
    openapi_extra=screens("PRD-14"),
)
async def create_product_export_control(
    product_id: uuid.UUID,
    body: ClassificationCreate,
    request: Request,
    response: Response,
    service: Classifications,
    idempotency: Idempotency,
    idempotency_key: Annotated[str | None, Header()] = None,
) -> ExportClassificationRead:
    row = await idempotency.run(
        idempotency_key,
        method="POST",
        path=request.url.path,
        body=body,
        status=status.HTTP_201_CREATED,
        call=lambda: service.create(product_id, body),
        model=ExportClassificationRead,
    )
    response.headers["ETag"] = etag_for(row.version)
    return row


@products_router.patch(
    "/{product_id}/export-controls/{classification_id}",
    response_model=ExportClassificationRead,
    dependencies=MASTER_WRITE,
    summary="Change a classification (a new code takes the list version in force)",
    openapi_extra=screens("PRD-14"),
)
async def update_product_export_control(
    product_id: uuid.UUID,
    classification_id: uuid.UUID,
    body: ClassificationUpdate,
    response: Response,
    service: Classifications,
    if_match: Annotated[str | None, Header()] = None,
) -> ExportClassificationRead:
    row = await service.update(
        product_id, classification_id, body, expected_version=parse_if_match(if_match)
    )
    response.headers["ETag"] = etag_for(row.version)
    return row


@products_router.delete(
    "/{product_id}/export-controls/{classification_id}",
    status_code=status.HTTP_204_NO_CONTENT,
    dependencies=MASTER_WRITE,
    summary="Archive a classification",
    openapi_extra=screens("PRD-14"),
)
async def delete_product_export_control(
    product_id: uuid.UUID,
    classification_id: uuid.UUID,
    service: Classifications,
    if_match: Annotated[str | None, Header()] = None,
) -> None:
    await service.archive(product_id, classification_id, expected_version=parse_if_match(if_match))


# ---------------------------------------------------------------- licences (ECL-01, ECL-02)


@router.get(
    "",
    response_model=ExportLicencePage,
    dependencies=TRADE_READ,
    summary="Export licences with their balances and status, newest first",
    openapi_extra=screens("ECL-01"),
)
async def list_export_licences(
    service: Licences,
    regime: Annotated[str | None, Query(max_length=64)] = None,
    valid_on: Annotated[date | None, Query(description="Only licences valid on this date.")] = None,
    q: Annotated[
        str | None,
        Query(
            max_length=200,
            description="Number, authority, general licence name, end user or item code.",
        ),
    ] = None,
    include_archived: IncludeArchived = False,
    cursor: str | None = None,
    limit: Annotated[int | None, Query(ge=1, le=200)] = None,
) -> ExportLicencePage:
    return await service.list(
        regime=regime,
        valid_on=valid_on,
        q=q,
        include_archived=include_archived,
        cursor=cursor,
        limit=limit,
    )


@router.post(
    "",
    response_model=ExportLicenceRead,
    status_code=status.HTTP_201_CREATED,
    dependencies=TRADE_WRITE,
    summary="Record an export licence (individual, global or general)",
    description=(
        "422 `export_control_regime_unknown` when no pack the workspace works with states the "
        "regime; 409 `licence_number_exists` when the regime already has a licence with this "
        "number."
    ),
    openapi_extra=screens("ECL-01"),
)
async def create_export_licence(
    body: ExportLicenceCreate,
    request: Request,
    response: Response,
    service: Licences,
    idempotency: Idempotency,
    idempotency_key: Annotated[str | None, Header()] = None,
) -> ExportLicenceRead:
    row = await idempotency.run(
        idempotency_key,
        method="POST",
        path=request.url.path,
        body=body,
        status=status.HTTP_201_CREATED,
        call=lambda: service.create(body),
        model=ExportLicenceRead,
        reload=service.get,
    )
    response.headers["ETag"] = etag_for(row.version)
    return row


@router.get(
    "/{licence_id}",
    response_model=ExportLicenceRead,
    dependencies=TRADE_READ,
    summary="One export licence with its balances, status and drawdowns",
    openapi_extra=screens("ECL-02"),
)
async def get_export_licence(
    licence_id: uuid.UUID, response: Response, service: Licences
) -> ExportLicenceRead:
    row = await service.get(licence_id)
    response.headers["ETag"] = etag_for(row.version)
    return row


@router.patch(
    "/{licence_id}",
    response_model=ExportLicenceRead,
    dependencies=TRADE_WRITE,
    summary="Change an export licence (what was drawn changes only through drawdowns)",
    openapi_extra=screens("ECL-02"),
)
async def update_export_licence(
    licence_id: uuid.UUID,
    body: ExportLicenceUpdate,
    response: Response,
    service: Licences,
    if_match: Annotated[str | None, Header()] = None,
) -> ExportLicenceRead:
    row = await service.update(licence_id, body, expected_version=parse_if_match(if_match))
    response.headers["ETag"] = etag_for(row.version)
    return row


@router.delete(
    "/{licence_id}",
    status_code=status.HTTP_204_NO_CONTENT,
    dependencies=TRADE_WRITE,
    summary="Archive an export licence (409 while drawdowns against it stand)",
    openapi_extra=screens("ECL-02"),
)
async def delete_export_licence(
    licence_id: uuid.UUID,
    service: Licences,
    if_match: Annotated[str | None, Header()] = None,
) -> None:
    await service.archive(licence_id, expected_version=parse_if_match(if_match))


@router.get(
    "/{licence_id}/end-user-statements",
    response_model=EndUserStatementList,
    dependencies=TRADE_READ,
    summary="End-user statements kept with the licence, oldest first",
    openapi_extra=screens("ECL-02"),
)
async def list_export_licence_end_user_statements(
    licence_id: uuid.UUID, service: Licences
) -> EndUserStatementList:
    return await service.list_statements(licence_id)


@router.post(
    "/{licence_id}/end-user-statements",
    response_model=EndUserStatementRead,
    status_code=status.HTTP_201_CREATED,
    dependencies=TRADE_WRITE,
    summary="Attach a signed end-user statement (a stored document) to the licence",
    openapi_extra=screens("ECL-02"),
)
async def create_export_licence_end_user_statement(
    licence_id: uuid.UUID,
    body: EndUserStatementCreate,
    request: Request,
    service: Licences,
    idempotency: Idempotency,
    idempotency_key: Annotated[str | None, Header()] = None,
) -> EndUserStatementRead:
    return await idempotency.run(
        idempotency_key,
        method="POST",
        path=request.url.path,
        body=body,
        status=status.HTTP_201_CREATED,
        call=lambda: service.add_statement(licence_id, body),
        model=EndUserStatementRead,
    )


@router.delete(
    "/{licence_id}/end-user-statements/{statement_id}",
    status_code=status.HTTP_204_NO_CONTENT,
    dependencies=TRADE_WRITE,
    summary="Remove an end-user statement from the licence (archived)",
    openapi_extra=screens("ECL-02"),
)
async def delete_export_licence_end_user_statement(
    licence_id: uuid.UUID, statement_id: uuid.UUID, service: Licences
) -> None:
    await service.archive_statement(licence_id, statement_id)


# --- #510 drawdowns by hand (ECL-02, ADR 0455 §5)
from app.api.deps import get_manual_drawdown_service  # noqa: E402
from app.schemas.export_controls import DrawdownCreate, DrawdownReverse  # noqa: E402
from app.services.export_controls.manual_drawdowns import ManualDrawdownService  # noqa: E402

ManualDrawdowns = Annotated[ManualDrawdownService, Depends(get_manual_drawdown_service)]


@router.post(
    "/{licence_id}/drawdowns/{drawdown_id}/reverse",
    response_model=ExportLicenceRead,
    dependencies=TRADE_WRITE,
    summary="Give back a drawdown (approvers, with a reason)",
    description=(
        "Needs `approvals:decide` too (403 `drawdown_reverse_forbidden`). The customs declaration "
        "is not changed. 404 `drawdown_not_found`; 409 `subject_archived` or "
        "`drawdown_already_reversed` (before the version check); If-Match is the licence's ETag."
    ),
    openapi_extra=screens("ECL-02"),
)
async def reverse_export_licence_drawdown(
    licence_id: uuid.UUID,
    drawdown_id: uuid.UUID,
    body: DrawdownReverse,
    response: Response,
    service: ManualDrawdowns,
    if_match: Annotated[str | None, Header()] = None,
) -> ExportLicenceRead:
    row = await service.give_back(
        licence_id, drawdown_id, body, expected_version=parse_if_match(if_match)
    )
    response.headers["ETag"] = etag_for(row.version)
    return row


@router.post(
    "/{licence_id}/drawdowns",
    response_model=ExportLicenceRead,
    status_code=status.HTTP_201_CREATED,
    dependencies=TRADE_WRITE,
    summary="Record a drawdown by hand",
    description=(
        "The value is in the licence's currency, the quantity in its unit. 422 "
        "`drawdown_amount_required`, `drawdown_value_not_tracked`, "
        "`drawdown_quantity_not_tracked`, `amount_precision`, `drawdown_shipment_invalid`, "
        "`drawdown_line_invalid`. If-Match is the licence's ETag."
    ),
    openapi_extra=screens("ECL-02"),
)
async def create_export_licence_drawdown(
    licence_id: uuid.UUID,
    body: DrawdownCreate,
    request: Request,
    response: Response,
    service: ManualDrawdowns,
    idempotency: Idempotency,
    if_match: Annotated[str | None, Header()] = None,
    idempotency_key: Annotated[str | None, Header()] = None,
) -> ExportLicenceRead:
    expected = parse_if_match(if_match)
    row = await idempotency.run(
        idempotency_key,
        method="POST",
        path=request.url.path,
        body=body,
        status=status.HTTP_201_CREATED,
        call=lambda: service.record(licence_id, body, expected_version=expected),
        model=ExportLicenceRead,
    )
    response.headers["ETag"] = etag_for(row.version)
    return row


# --- end #510


# Where app/api/v1/router.py includes this module's routers (#799).
ROUTER_ORDER: Final[int] = 1460
EXTRA_ROUTERS: Final[tuple[tuple[int, APIRouter], ...]] = ((1450, products_router),)

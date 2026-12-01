"""Payments endpoints — thin: receivables (invoices), incoming payments and matching, FX rates,
realisation and incentives (BUILD_PROMPT §1.4 Payments, §5; ADR 0043-0045).

Reading invoices, realisation and incentives needs `finance:read` or `trade:read`; without
`finance:read` amounts are null (`amounts_visible: false`). Payments, suggestions, FX rates and
settings need `finance:read`; every write needs `finance:write`.
"""

from __future__ import annotations

import uuid
from typing import Annotated

from fastapi import (
    APIRouter,
    Depends,
    File,
    Form,
    Header,
    Query,
    Request,
    Response,
    UploadFile,
    status,
)

from app.api.deps import (
    get_collections_service,
    get_idempotency_service,
    get_incentive_service,
    get_payment_service,
    get_realisation_service,
    get_receivables_service,
    require,
    require_any,
)
from app.api.screens import screens
from app.api.uploads import read_capped
from app.core.config import get_settings
from app.core.exceptions import BadRequestError
from app.core.http import etag_for, parse_if_match
from app.core.payment_constants import (
    AgeingBucket,
    IncentiveStatus,
    InvoiceGroupBy,
    InvoiceStatus,
    PaymentStatus,
    RealisationStatus,
)
from app.core.permissions import Permission
from app.schemas.common import CurrencyCode
from app.schemas.pagination import Page
from app.schemas.payments import (
    AllocateRequest,
    AllocateResult,
    FxRateCreate,
    FxRateRead,
    IncentiveCreate,
    IncentiveRead,
    IncentiveUpdate,
    InvoiceBoard,
    InvoiceCreate,
    InvoiceDetail,
    InvoiceRead,
    PaymentCreate,
    PaymentDetail,
    PaymentRead,
    PaymentSettingsRead,
    PaymentSettingsUpdate,
    PaymentsSummary,
    RealisationRead,
    ReminderOutcome,
    StageRecord,
    StatementImportResult,
    SuggestionList,
)
from app.services.collections_service import CollectionsService
from app.services.idempotency_service import IdempotencyService
from app.services.incentive_service import IncentiveService
from app.services.payment_service import PaymentService
from app.services.realisation_service import RealisationService
from app.services.receivables_service import BOARD_PER_GROUP, ReceivablesService

STATUS_READ = [Depends(require_any(Permission.FINANCE_READ, Permission.TRADE_READ))]
FINANCE_READ = [Depends(require(Permission.FINANCE_READ))]
FINANCE_WRITE = [Depends(require(Permission.FINANCE_WRITE))]

Limit = Annotated[int | None, Query(ge=1, le=200)]
IfMatch = Annotated[str | None, Header()]
IdemKey = Annotated[str | None, Header()]

payments_router = APIRouter(prefix="/payments", tags=["payments"])
invoices_router = APIRouter(prefix="/invoices", tags=["payments"])
realisation_router = APIRouter(prefix="/realisations", tags=["payments"])
incentives_router = APIRouter(prefix="/incentives", tags=["payments"])
fx_router = APIRouter(prefix="/fx-rates", tags=["payments"])


def _optional_version(if_match: str | None) -> int | None:
    return parse_if_match(if_match) if if_match is not None else None


# ---------------------------------------------------------------- summary and settings


@payments_router.get(
    "/summary",
    response_model=PaymentsSummary,
    dependencies=STATUS_READ,
    openapi_extra=screens("PAY-01", "RCP-01", "RCP-02"),
)
async def payments_summary(
    service: ReceivablesService = Depends(get_receivables_service),
) -> PaymentsSummary:
    return await service.summary()


@payments_router.get(
    "/settings",
    response_model=PaymentSettingsRead,
    dependencies=FINANCE_READ,
    openapi_extra=screens("RCP-01", "RCP-02"),
)
async def get_payment_settings(
    response: Response, service: PaymentService = Depends(get_payment_service)
) -> PaymentSettingsRead:
    result = await service.get_settings()
    response.headers["ETag"] = etag_for(result.version)
    return result


@payments_router.put("/settings", response_model=PaymentSettingsRead, dependencies=FINANCE_WRITE)
async def update_payment_settings(
    body: PaymentSettingsUpdate,
    response: Response,
    if_match: IfMatch = None,
    service: PaymentService = Depends(get_payment_service),
) -> PaymentSettingsRead:
    result = await service.update_settings(body, expected_version=_optional_version(if_match))
    response.headers["ETag"] = etag_for(result.version)
    return result


# ---------------------------------------------------------------- invoices


@invoices_router.get(
    "",
    response_model=Page[InvoiceRead] | InvoiceBoard,
    dependencies=STATUS_READ,
    openapi_extra=screens("INV-01", "INV-02"),
)
async def list_invoices(
    status_: Annotated[list[InvoiceStatus] | None, Query(alias="status")] = None,
    bucket: AgeingBucket | None = None,
    customer_id: uuid.UUID | None = None,
    shipment_id: uuid.UUID | None = None,
    q: Annotated[str | None, Query(max_length=100)] = None,
    group_by: InvoiceGroupBy | None = None,
    show_empty: bool = False,
    cursor: str | None = None,
    limit: Limit = None,
    service: ReceivablesService = Depends(get_receivables_service),
) -> Page[InvoiceRead] | InvoiceBoard:
    if group_by is not None:
        if cursor is not None:
            raise BadRequestError("Use cursor without group_by, with the group's filter.")
        return await service.board(
            group_by=group_by,
            statuses=status_,
            bucket=bucket,
            customer_id=customer_id,
            q=q,
            show_empty=show_empty,
            per_group=limit or BOARD_PER_GROUP,
        )
    return await service.list(
        statuses=status_,
        bucket=bucket,
        customer_id=customer_id,
        shipment_id=shipment_id,
        q=q,
        cursor=cursor,
        limit=limit,
    )


@invoices_router.post(
    "",
    response_model=InvoiceDetail,
    status_code=status.HTTP_201_CREATED,
    dependencies=FINANCE_WRITE,
    openapi_extra=screens("INV-01", "INV-02"),
)
async def create_invoice(
    body: InvoiceCreate,
    request: Request,
    response: Response,
    idempotency_key: IdemKey = None,
    service: ReceivablesService = Depends(get_receivables_service),
    idempotency: IdempotencyService = Depends(get_idempotency_service),
) -> InvoiceDetail:
    result = await idempotency.run(
        idempotency_key,
        method="POST",
        path=request.url.path,
        body=body,
        status=status.HTTP_201_CREATED,
        call=lambda: service.create(body),
        model=InvoiceDetail,
    )
    response.headers["ETag"] = etag_for(result.version)
    return result


@invoices_router.get(
    "/{invoice_id}",
    response_model=InvoiceDetail,
    dependencies=STATUS_READ,
    openapi_extra=screens("INV-01", "INV-02"),
)
async def get_invoice(
    invoice_id: uuid.UUID,
    response: Response,
    service: ReceivablesService = Depends(get_receivables_service),
) -> InvoiceDetail:
    result = await service.get(invoice_id)
    response.headers["ETag"] = etag_for(result.version)
    return result


@invoices_router.post(
    "/{invoice_id}/reminders",
    response_model=ReminderOutcome,
    status_code=status.HTTP_201_CREATED,
    dependencies=FINANCE_WRITE,
    openapi_extra=screens("REM-01"),
)
async def draft_reminder(
    invoice_id: uuid.UUID, service: CollectionsService = Depends(get_collections_service)
) -> ReminderOutcome:
    """Draft the next payment reminder now; it lands in Approvals like every message."""
    return await service.draft_reminder(invoice_id)


# ---------------------------------------------------------------- payments


@payments_router.get(
    "",
    response_model=Page[PaymentRead],
    dependencies=FINANCE_READ,
    openapi_extra=screens("RCP-01", "RCP-02"),
)
async def list_payments(
    status_: Annotated[list[PaymentStatus] | None, Query(alias="status")] = None,
    payer_party_id: uuid.UUID | None = None,
    cursor: str | None = None,
    limit: Limit = None,
    service: PaymentService = Depends(get_payment_service),
) -> Page[PaymentRead]:
    return await service.list(
        statuses=status_, payer_party_id=payer_party_id, cursor=cursor, limit=limit
    )


@payments_router.post(
    "",
    response_model=PaymentDetail,
    status_code=status.HTTP_201_CREATED,
    dependencies=FINANCE_WRITE,
    openapi_extra=screens("RCP-01", "RCP-02"),
)
async def record_payment(
    body: PaymentCreate,
    request: Request,
    response: Response,
    idempotency_key: IdemKey = None,
    service: PaymentService = Depends(get_payment_service),
    idempotency: IdempotencyService = Depends(get_idempotency_service),
) -> PaymentDetail:
    result = await idempotency.run(
        idempotency_key,
        method="POST",
        path=request.url.path,
        body=body,
        status=status.HTTP_201_CREATED,
        call=lambda: service.record(body),
        model=PaymentDetail,
    )
    response.headers["ETag"] = etag_for(result.version)
    return result


@payments_router.post(
    "/statements",
    response_model=StatementImportResult,
    status_code=status.HTTP_201_CREATED,
    dependencies=FINANCE_WRITE,
    openapi_extra=screens("RCP-02"),
)
async def import_statement(
    file: Annotated[UploadFile, File()],
    currency: Annotated[CurrencyCode | None, Form()] = None,
    service: PaymentService = Depends(get_payment_service),
) -> StatementImportResult:
    """A bank statement (CSV or MT940): each credit becomes a payment to match; lines already
    recorded are skipped. `currency` is used when a CSV has no currency column."""
    data = await read_capped(file, get_settings().statement_max_bytes)
    return await service.import_statement(data, default_currency=currency)


@payments_router.get(
    "/{payment_id}",
    response_model=PaymentDetail,
    dependencies=FINANCE_READ,
    openapi_extra=screens("RCP-01", "RCP-02"),
)
async def get_payment(
    payment_id: uuid.UUID,
    response: Response,
    service: PaymentService = Depends(get_payment_service),
) -> PaymentDetail:
    result = await service.get(payment_id)
    response.headers["ETag"] = etag_for(result.version)
    return result


@payments_router.get(
    "/{payment_id}/suggestions",
    response_model=SuggestionList,
    dependencies=FINANCE_READ,
    openapi_extra=screens("RCP-03"),
)
async def payment_suggestions(
    payment_id: uuid.UUID, service: PaymentService = Depends(get_payment_service)
) -> SuggestionList:
    return await service.suggestions(payment_id)


@payments_router.post(
    "/{payment_id}/allocate",
    response_model=AllocateResult,
    dependencies=FINANCE_WRITE,
    openapi_extra=screens("RCP-03"),
)
async def allocate_payment(
    payment_id: uuid.UUID,
    body: AllocateRequest,
    response: Response,
    if_match: IfMatch = None,
    service: PaymentService = Depends(get_payment_service),
) -> AllocateResult:
    """A person confirms which invoices this payment settles (usually a suggestion's lines)."""
    result = await service.allocate(payment_id, body, expected_version=_optional_version(if_match))
    response.headers["ETag"] = etag_for(result.payment.version)
    return result


# ---------------------------------------------------------------- FX rates


@fx_router.get(
    "", response_model=Page[FxRateRead], dependencies=FINANCE_READ, openapi_extra=screens("FX-01")
)
async def list_fx_rates(
    base: CurrencyCode | None = None,
    quote: CurrencyCode | None = None,
    cursor: str | None = None,
    limit: Limit = None,
    service: PaymentService = Depends(get_payment_service),
) -> Page[FxRateRead]:
    return await service.list_rates(base=base, quote=quote, cursor=cursor, limit=limit)


@fx_router.post(
    "",
    response_model=FxRateRead,
    status_code=status.HTTP_201_CREATED,
    dependencies=FINANCE_WRITE,
    openapi_extra=screens("FX-01"),
)
async def record_fx_rate(
    body: FxRateCreate, service: PaymentService = Depends(get_payment_service)
) -> FxRateRead:
    """Record (or correct) the rate for a currency pair, day and source."""
    return await service.create_rate(body)


# ---------------------------------------------------------------- realisation


@realisation_router.get(
    "",
    response_model=Page[RealisationRead],
    dependencies=STATUS_READ,
    openapi_extra=screens("RLS-01", "RLS-04"),
)
async def list_realisations(
    status_: Annotated[list[RealisationStatus] | None, Query(alias="status")] = None,
    stage: Annotated[str | None, Query(pattern=r"^[a-z][a-z0-9_]{1,47}$")] = None,
    invoice_id: uuid.UUID | None = None,
    shipment_id: uuid.UUID | None = None,
    cursor: str | None = None,
    limit: Limit = None,
    service: RealisationService = Depends(get_realisation_service),
) -> Page[RealisationRead]:
    return await service.list(
        statuses=status_,
        stage=stage,
        invoice_id=invoice_id,
        shipment_id=shipment_id,
        cursor=cursor,
        limit=limit,
    )


@realisation_router.post(
    "/{realisation_id}/stages",
    response_model=RealisationRead,
    dependencies=FINANCE_WRITE,
    openapi_extra=screens("RLS-01", "RLS-04"),
)
async def record_realisation_stage(
    realisation_id: uuid.UUID,
    body: StageRecord,
    response: Response,
    if_match: IfMatch = None,
    service: RealisationService = Depends(get_realisation_service),
) -> RealisationRead:
    """Record the next step (e.g. FIRA received, e-BRC filed). EximFlow never files anything."""
    result = await service.record_stage(
        realisation_id, body, expected_version=_optional_version(if_match)
    )
    response.headers["ETag"] = etag_for(result.version)
    return result


# ---------------------------------------------------------------- incentives


@incentives_router.get(
    "",
    response_model=Page[IncentiveRead],
    dependencies=STATUS_READ,
    openapi_extra=screens("INC-01", "INC-02"),
)
async def list_incentives(
    status_: Annotated[list[IncentiveStatus] | None, Query(alias="status")] = None,
    programme: Annotated[str | None, Query(max_length=48)] = None,
    shipment_id: uuid.UUID | None = None,
    cursor: str | None = None,
    limit: Limit = None,
    service: IncentiveService = Depends(get_incentive_service),
) -> Page[IncentiveRead]:
    return await service.list(
        statuses=status_, programme=programme, shipment_id=shipment_id, cursor=cursor, limit=limit
    )


@incentives_router.post(
    "",
    response_model=IncentiveRead,
    status_code=status.HTTP_201_CREATED,
    dependencies=FINANCE_WRITE,
    openapi_extra=screens("INC-01", "INC-02"),
)
async def create_incentive(
    body: IncentiveCreate,
    response: Response,
    service: IncentiveService = Depends(get_incentive_service),
) -> IncentiveRead:
    result = await service.create(body)
    response.headers["ETag"] = etag_for(result.version)
    return result


@incentives_router.get(
    "/{incentive_id}",
    response_model=IncentiveRead,
    dependencies=STATUS_READ,
    openapi_extra=screens("INC-01", "INC-02"),
)
async def get_incentive(
    incentive_id: uuid.UUID,
    response: Response,
    service: IncentiveService = Depends(get_incentive_service),
) -> IncentiveRead:
    result = await service.get(incentive_id)
    response.headers["ETag"] = etag_for(result.version)
    return result


@incentives_router.patch(
    "/{incentive_id}",
    response_model=IncentiveRead,
    dependencies=FINANCE_WRITE,
    openapi_extra=screens("INC-01", "INC-02"),
)
async def update_incentive(
    incentive_id: uuid.UUID,
    body: IncentiveUpdate,
    response: Response,
    if_match: IfMatch = None,
    service: IncentiveService = Depends(get_incentive_service),
) -> IncentiveRead:
    result = await service.update(incentive_id, body, expected_version=parse_if_match(if_match))
    response.headers["ETag"] = etag_for(result.version)
    return result


routers = (payments_router, invoices_router, realisation_router, incentives_router, fx_router)

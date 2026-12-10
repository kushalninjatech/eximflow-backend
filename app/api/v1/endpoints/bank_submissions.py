"""Bank submissions (BNK-01…04, LC-03f; ADR 0100): bills under an LC, D/P, D/A or direct, their
discrepancies, acceptance and maturity — thin.

Writes take `trade:write` (documentation teams lodge bills) or `finance:write` (finance follows them
up). Versioned records answer with an `ETag`; writes take `If-Match`; creates accept an
`Idempotency-Key`. Nothing here talks to a bank: people record what the bank did.
"""

from __future__ import annotations

import uuid
from typing import Annotated, Final

from fastapi import APIRouter, Depends, Header, Query, Request, Response, status

from app.api.deps import (
    get_bank_submission_service,
    get_idempotency_service,
    require,
    require_any,
)
from app.api.screens import screens
from app.core.bank_constants import BankRoute, BankSubmissionStatus
from app.core.http import etag_for, parse_if_match
from app.core.permissions import Permission
from app.schemas.bank_submission import (
    AcceptanceIn,
    BankSubmissionCreate,
    BankSubmissionRead,
    BankSubmissionUpdate,
    DiscrepancyCreate,
    DiscrepancyRead,
    DiscrepancyUpdate,
    SubmissionTransitionIn,
)
from app.schemas.pagination import Page
from app.services.bank_submission_service import BankSubmissionService
from app.services.idempotency_service import IdempotencyService

router = APIRouter(prefix="/bank-submissions", tags=["bank submissions"])

READ = [Depends(require(Permission.TRADE_READ))]
WRITE = [Depends(require_any(Permission.TRADE_WRITE, Permission.FINANCE_WRITE))]
Service = Annotated[BankSubmissionService, Depends(get_bank_submission_service)]
ITEM = "/{bank_submission_id}"
RECORD = screens("BNK-01", "BNK-02", "LC-03f")


@router.get(
    "",
    response_model=Page[BankSubmissionRead],
    dependencies=READ,
    openapi_extra=RECORD,
    summary="List bank submissions",
)
async def list_bank_submissions(
    service: Service,
    route: BankRoute | None = None,
    status_: Annotated[BankSubmissionStatus | None, Query(alias="status")] = None,
    lc_id: uuid.UUID | None = None,
    shipment_id: uuid.UUID | None = None,
    overdue: bool = False,
    cursor: str | None = None,
    limit: Annotated[int | None, Query(ge=1, le=200)] = None,
) -> Page[BankSubmissionRead]:
    """Bills newest first; `overdue=true`: accepted and past maturity without settlement."""
    return await service.list_submissions(
        route=route,
        status=status_,
        lc_id=lc_id,
        shipment_id=shipment_id,
        overdue=overdue,
        cursor=cursor,
        limit=limit,
    )


@router.post(
    "",
    response_model=BankSubmissionRead,
    status_code=status.HTTP_201_CREATED,
    dependencies=WRITE,
    openapi_extra=RECORD,
    summary="Record a bank submission",
)
async def create_bank_submission(
    body: BankSubmissionCreate,
    request: Request,
    response: Response,
    service: Service,
    idempotency: Annotated[IdempotencyService, Depends(get_idempotency_service)],
    idempotency_key: Annotated[str | None, Header()] = None,
) -> BankSubmissionRead:
    """A draft bill: route, bank, shipments, documents, amount and tenor. Under an LC the amount
    must fit the LC's balance and currency."""
    sub = await idempotency.run(
        idempotency_key,
        method="POST",
        path=request.url.path,
        body=body,
        status=status.HTTP_201_CREATED,
        call=lambda: service.create(body),
        model=BankSubmissionRead,
    )
    response.headers["ETag"] = etag_for(sub.version)
    return sub


@router.get(
    ITEM,
    response_model=BankSubmissionRead,
    dependencies=READ,
    openapi_extra=RECORD,
    summary="Get a bank submission",
)
async def get_bank_submission(
    bank_submission_id: uuid.UUID, response: Response, service: Service
) -> BankSubmissionRead:
    sub = await service.get(bank_submission_id)
    response.headers["ETag"] = etag_for(sub.version)
    return sub


@router.patch(
    ITEM,
    response_model=BankSubmissionRead,
    dependencies=WRITE,
    openapi_extra=RECORD,
    summary="Update a bank submission",
)
async def update_bank_submission(
    bank_submission_id: uuid.UUID,
    body: BankSubmissionUpdate,
    response: Response,
    service: Service,
    if_match: Annotated[str | None, Header()] = None,
) -> BankSubmissionRead:
    """Drafts take every term; once with the bank, only the reference, counterparty bank, notes
    and documents (409 `submission_locked`)."""
    sub = await service.update(bank_submission_id, body, expected_version=parse_if_match(if_match))
    response.headers["ETag"] = etag_for(sub.version)
    return sub


@router.post(
    f"{ITEM}/transitions",
    response_model=BankSubmissionRead,
    dependencies=WRITE,
    openapi_extra=RECORD,
    summary="Move a bank submission",
)
async def transition_bank_submission(
    bank_submission_id: uuid.UUID,
    body: SubmissionTransitionIn,
    response: Response,
    service: Service,
    if_match: Annotated[str | None, Header()] = None,
) -> BankSubmissionRead:
    """`submitted` (date, the bank's reference such as the FBN), `forwarded`, `settled` (date,
    amount received), `refused` or `cancelled` (a reason)."""
    sub = await service.transition(
        bank_submission_id, body, expected_version=parse_if_match(if_match)
    )
    response.headers["ETag"] = etag_for(sub.version)
    return sub


@router.post(
    f"{ITEM}/discrepancies",
    response_model=DiscrepancyRead,
    status_code=status.HTTP_201_CREATED,
    dependencies=WRITE,
    openapi_extra=screens("BNK-03"),
    summary="Record a bank discrepancy",
)
async def add_bank_discrepancy(
    bank_submission_id: uuid.UUID,
    body: DiscrepancyCreate,
    response: Response,
    service: Service,
) -> DiscrepancyRead:
    discrepancy = await service.add_discrepancy(bank_submission_id, body)
    response.headers["ETag"] = etag_for(discrepancy.version)
    return discrepancy


@router.patch(
    f"{ITEM}/discrepancies/{{discrepancy_id}}",
    response_model=DiscrepancyRead,
    dependencies=WRITE,
    openapi_extra=screens("BNK-03"),
    summary="Resolve a bank discrepancy",
)
async def update_bank_discrepancy(
    bank_submission_id: uuid.UUID,
    discrepancy_id: uuid.UUID,
    body: DiscrepancyUpdate,
    response: Response,
    service: Service,
    if_match: Annotated[str | None, Header()] = None,
) -> DiscrepancyRead:
    """`waiver_sought`, then `corrected`, `waived` or `refused` (with the date and a note)."""
    discrepancy = await service.update_discrepancy(
        bank_submission_id, discrepancy_id, body, expected_version=parse_if_match(if_match)
    )
    response.headers["ETag"] = etag_for(discrepancy.version)
    return discrepancy


@router.post(
    f"{ITEM}/acceptance",
    response_model=BankSubmissionRead,
    dependencies=WRITE,
    openapi_extra=screens("BNK-04"),
    summary="Record the acceptance of a bill",
)
async def accept_bank_submission(
    bank_submission_id: uuid.UUID,
    body: AcceptanceIn,
    response: Response,
    service: Service,
    if_match: Annotated[str | None, Header()] = None,
) -> BankSubmissionRead:
    """Usance bills only: acceptance date, maturity and the bank's reference. A task follows on
    the maturity date if the bill isn't settled by then."""
    sub = await service.accept(bank_submission_id, body, expected_version=parse_if_match(if_match))
    response.headers["ETag"] = etag_for(sub.version)
    return sub


# Where app/api/v1/router.py includes this module's routers (#799).
ROUTER_ORDER: Final[int] = 450

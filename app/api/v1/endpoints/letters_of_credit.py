"""Letters of credit: by hand or from MT700 text, edits, lifecycle, scrutiny, links, utilisation
and amendments (LC-01…06, ADRs 0034, 0099) — thin."""

from __future__ import annotations

import uuid
from typing import Annotated, Final

from fastapi import APIRouter, Body, Depends, Header, Query, Request, Response, status
from fastapi.responses import JSONResponse

from app.api.deps import (
    get_current_user,
    get_idempotency_service,
    get_import_lc_service,
    get_lc_member_service,
    require,
    require_any,
)
from app.api.screens import screens
from app.core.http import etag_for, parse_if_match
from app.core.permissions import Permission
from app.core.rules_constants import LCRole, LCStatus
from app.schemas.auth import CurrentUser
from app.schemas.letter_of_credit import (
    LCAmendmentCreate,
    LCAmendmentDecision,
    LCAmendmentRead,
    LCApplicationSubmitted,
    LCCreate,
    LCFromPurchaseOrder,
    LCLinkCreate,
    LCLinkRead,
    LCRead,
    LCTransitionIn,
    LCUpdate,
    ScrutinyRead,
    ScrutinyUpdate,
    UtilisationRead,
)
from app.schemas.pagination import Page
from app.services.idempotency_service import IdempotencyService
from app.services.import_lc_service import ImportLCService
from app.services.letter_of_credit_service import LetterOfCreditService

router = APIRouter(prefix="/letters-of-credit", tags=["letters of credit"])

READ = [Depends(require(Permission.TRADE_READ))]
WRITE = [Depends(require(Permission.TRADE_WRITE))]
# --- #349 import lc: export LCs need trade:write, import LCs finance:write; the service checks
# the one the LC's role needs (ADR 0397 §6).
ROLE_WRITE = [Depends(require_any(Permission.TRADE_WRITE, Permission.FINANCE_WRITE))]


async def _require_create(
    request: Request, current: Annotated[CurrentUser, Depends(get_current_user)]
) -> None:
    """`POST /letters-of-credit`: `trade:write`, or `finance:write` when the body says
    `role: "applicant"` (an import LC). Read from the raw body so a member without either is
    refused (403) before the body is validated; the service checks the LC's role again."""
    try:
        body = await request.json()
    except ValueError:
        body = None
    applicant = isinstance(body, dict) and body.get("role") == LCRole.APPLICANT.value
    await require(Permission.FINANCE_WRITE if applicant else Permission.TRADE_WRITE)(current)


CREATE_WRITE = [Depends(_require_create)]
Service = Annotated[LetterOfCreditService, Depends(get_lc_member_service)]
Imports = Annotated[ImportLCService, Depends(get_import_lc_service)]


@router.post(
    "",
    response_model=LCRead,
    status_code=status.HTTP_201_CREATED,
    dependencies=CREATE_WRITE,
    openapi_extra=screens("LC-02"),
)
async def create_letter_of_credit(
    body: LCCreate,
    request: Request,
    response: Response,
    service: Service,
    idempotency: Annotated[IdempotencyService, Depends(get_idempotency_service)],
    idempotency_key: Annotated[str | None, Header()] = None,
) -> LCRead:
    """Paste the MT700 (`mt700`) or enter the terms by hand (`lc_number`, `expiry_date`,
    `currency`, `amount` and the rest), not both. A shipment or sales order given here is linked.
    `role: "applicant"` records an import LC application (`finance:write`; the LC number is then
    optional, ADR 0397)."""
    lc = await idempotency.run(
        idempotency_key,
        method="POST",
        path=request.url.path,
        body=body,
        status=status.HTTP_201_CREATED,
        call=lambda: service.create(body),
        model=LCRead,
    )
    response.headers["ETag"] = etag_for(lc.version)
    return lc


@router.get(
    "", response_model=Page[LCRead], dependencies=READ, openapi_extra=screens("LC-01", "LC-03")
)
async def list_letters_of_credit(
    service: Service,
    shipment_id: uuid.UUID | None = None,
    status_: Annotated[LCStatus | None, Query(alias="status")] = None,
    cursor: str | None = None,
    limit: Annotated[int | None, Query(ge=1, le=200)] = None,
    role: LCRole | None = None,
) -> Page[LCRead]:
    """`role`: only export (`beneficiary`) or import (`applicant`) LCs; both by default (import LCs
    only for members with `finance:read`)."""
    return await service.list_lcs(
        shipment_id=shipment_id, status=status_, cursor=cursor, limit=limit, role=role
    )


@router.get(
    "/{letter_of_credit_id}",
    response_model=LCRead,
    dependencies=READ,
    openapi_extra=screens("LC-01", "LC-03"),
)
async def get_letter_of_credit(
    letter_of_credit_id: uuid.UUID, response: Response, service: Service
) -> LCRead:
    lc = await service.get(letter_of_credit_id)
    response.headers["ETag"] = etag_for(lc.version)
    return lc


@router.get(
    "/{letter_of_credit_id}/amendments",
    response_model=list[LCAmendmentRead],
    dependencies=READ,
    openapi_extra=screens("LC-03d", "LC-05"),
)
async def list_lc_amendments(
    letter_of_credit_id: uuid.UUID, service: Service
) -> list[LCAmendmentRead]:
    return await service.list_amendments(letter_of_credit_id)


@router.post(
    "/{letter_of_credit_id}/amendments",
    response_model=LCAmendmentRead,
    status_code=status.HTTP_201_CREATED,
    dependencies=ROLE_WRITE,
    openapi_extra=screens("LC-03d", "LC-05"),
)
async def add_lc_amendment(
    letter_of_credit_id: uuid.UUID, body: LCAmendmentCreate, service: Service
) -> LCAmendmentRead:
    return await service.add_amendment(letter_of_credit_id, body)


@router.post(
    "/{letter_of_credit_id}/amendments/{amendment_id}/accept",
    response_model=LCAmendmentRead,
    dependencies=ROLE_WRITE,
    openapi_extra=screens("LC-03d", "LC-05"),
)
async def accept_lc_amendment(
    letter_of_credit_id: uuid.UUID,
    amendment_id: uuid.UUID,
    service: Service,
    body: Annotated[LCAmendmentDecision | None, Body()] = None,
) -> LCAmendmentRead:
    return await service.accept_amendment(
        letter_of_credit_id, amendment_id, body.note if body else None
    )


@router.post(
    "/{letter_of_credit_id}/amendments/{amendment_id}/reject",
    response_model=LCAmendmentRead,
    dependencies=ROLE_WRITE,
    openapi_extra=screens("LC-03d", "LC-05"),
)
async def reject_lc_amendment(
    letter_of_credit_id: uuid.UUID,
    amendment_id: uuid.UUID,
    service: Service,
    body: Annotated[LCAmendmentDecision | None, Body()] = None,
) -> LCAmendmentRead:
    return await service.reject_amendment(
        letter_of_credit_id, amendment_id, body.note if body else None
    )


ITEM = "/{letter_of_credit_id}"


@router.patch(
    ITEM,
    response_model=LCRead,
    dependencies=ROLE_WRITE,
    openapi_extra=screens("LC-03a"),
)
async def update_letter_of_credit(
    letter_of_credit_id: uuid.UUID,
    body: LCUpdate,
    response: Response,
    service: Service,
    if_match: Annotated[str | None, Header()] = None,
) -> LCRead:
    """Edit the terms (only the fields sent). 46A/47A changes re-split the clauses; scrutiny
    decisions on changed clauses become stale."""
    lc = await service.update(letter_of_credit_id, body, expected_version=parse_if_match(if_match))
    response.headers["ETag"] = etag_for(lc.version)
    return lc


@router.post(
    f"{ITEM}/transitions",
    response_model=LCRead,
    dependencies=ROLE_WRITE,
    openapi_extra=screens("LC-03a"),
    responses={status.HTTP_202_ACCEPTED: {"model": LCApplicationSubmitted}},
)
async def transition_letter_of_credit(
    letter_of_credit_id: uuid.UUID,
    body: LCTransitionIn,
    response: Response,
    service: Service,
    imports: Imports,
    if_match: Annotated[str | None, Header()] = None,
) -> LCRead | JSONResponse:
    """Review moves, or end it: `closed` (no open drawing), `cancelled` (a reason, no live
    drawing) or `expired` (after the expiry date). On an import LC, `applied` submits the
    application to Approvals (202 with the approval; the LC moves when it is approved) and
    `issued` needs the bank's LC number and issue date on the LC first."""
    if body.to is LCStatus.APPLIED:
        submitted = await imports.submit_application(
            letter_of_credit_id, body, expected_version=parse_if_match(if_match)
        )
        return JSONResponse(
            status_code=status.HTTP_202_ACCEPTED, content=submitted.model_dump(mode="json")
        )
    lc = await service.transition(
        letter_of_credit_id, body, expected_version=parse_if_match(if_match)
    )
    response.headers["ETag"] = etag_for(lc.version)
    return lc


@router.get(
    f"{ITEM}/scrutiny",
    response_model=ScrutinyRead,
    dependencies=READ,
    openapi_extra=screens("LC-03c", "LC-04"),
)
async def get_lc_scrutiny(
    letter_of_credit_id: uuid.UUID, response: Response, service: Service
) -> ScrutinyRead:
    """Every clause with its flags and the decision on it (stale when the clause changed)."""
    scrutiny = await service.scrutiny(letter_of_credit_id)
    response.headers["ETag"] = etag_for(scrutiny.version)
    return scrutiny


@router.put(
    f"{ITEM}/scrutiny",
    response_model=ScrutinyRead,
    dependencies=ROLE_WRITE,
    openapi_extra=screens("LC-03c", "LC-04"),
)
async def put_lc_scrutiny(
    letter_of_credit_id: uuid.UUID,
    body: ScrutinyUpdate,
    response: Response,
    service: Service,
    if_match: Annotated[str | None, Header()] = None,
) -> ScrutinyRead:
    """Replaces the decisions (`ok`, `amend` with wording, `accept_risk` with a comment). Its
    ETag is the scrutiny's own: send `If-Match: W/"0"` the first time."""
    scrutiny = await service.put_scrutiny(
        letter_of_credit_id, body, expected_version=parse_if_match(if_match)
    )
    response.headers["ETag"] = etag_for(scrutiny.version)
    return scrutiny


@router.post(
    f"{ITEM}/links",
    response_model=LCLinkRead,
    status_code=status.HTTP_201_CREATED,
    dependencies=WRITE,
    openapi_extra=screens("LC-06"),
)
async def link_letter_of_credit(
    letter_of_credit_id: uuid.UUID, body: LCLinkCreate, service: Service
) -> LCLinkRead:
    """Link a sales order or a shipment (a shipment without an LC gets this one as its own)."""
    return await service.add_link(letter_of_credit_id, body)


@router.delete(
    f"{ITEM}/links/{{link_id}}",
    status_code=status.HTTP_204_NO_CONTENT,
    dependencies=WRITE,
    openapi_extra=screens("LC-06"),
)
async def unlink_letter_of_credit(
    letter_of_credit_id: uuid.UUID, link_id: uuid.UUID, service: Service
) -> None:
    """Archives the link; 409 `has_dependents` while a live drawing covers the shipment."""
    await service.remove_link(letter_of_credit_id, link_id)


@router.get(
    f"{ITEM}/utilisation",
    response_model=UtilisationRead,
    dependencies=READ,
    openapi_extra=screens("LC-03e"),
)
async def get_lc_utilisation(letter_of_credit_id: uuid.UUID, service: Service) -> UtilisationRead:
    """Drawings, drawn and settled amounts, balance within the tolerance (UCP 600 art. 30), linked
    orders and shipments, countdowns."""
    return await service.utilisation(letter_of_credit_id)


# --- #349 import lc (ADR 0397)
@router.post(
    "/from-purchase-order/{purchase_order_id}",
    response_model=LCRead,
    status_code=status.HTTP_201_CREATED,
    dependencies=[Depends(require(Permission.FINANCE_WRITE))],
    openapi_extra=screens("LC-02"),
)
async def create_import_lc_from_po(
    purchase_order_id: uuid.UUID,
    body: LCFromPurchaseOrder,
    request: Request,
    response: Response,
    imports: Imports,
    idempotency: Annotated[IdempotencyService, Depends(get_idempotency_service)],
    idempotency_key: Annotated[str | None, Header()] = None,
) -> LCRead:
    """Draft an import LC application for an import purchase order: send the requested expiry;
    amount, currency, beneficiary (the supplier), applicant, goods, ports and latest shipment date
    come from the PO. 422 `purchase_order_not_import`, `purchase_order_not_priced`,
    `beneficiary_not_supplier`."""
    lc = await idempotency.run(
        idempotency_key,
        method="POST",
        path=request.url.path,
        body=body,
        status=status.HTTP_201_CREATED,
        call=lambda: imports.create_from_po(purchase_order_id, body),
        model=LCRead,
    )
    response.headers["ETag"] = etag_for(lc.version)
    return lc


# --- end #349


# Where app/api/v1/router.py includes this module's routers (#799).
ROUTER_ORDER: Final[int] = 460

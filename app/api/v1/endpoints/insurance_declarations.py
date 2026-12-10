"""Insurance declarations — thin endpoints (ADR 0354 "Declarations", INS-01, SHP-03). Declarations
carry the insured value and premium: `finance:read` to read, `finance:write` to write. PATCH and
transitions need `If-Match`; the create takes an `Idempotency-Key`. Recording a declaration sends
nothing to the insurer."""

from __future__ import annotations

import uuid
from typing import Annotated, Final

from fastapi import APIRouter, Depends, Header, Query, Request, Response, status

from app.api.deps import get_idempotency_service, get_insurance_declaration_service, require
from app.api.screens import screens
from app.core.http import etag_for, parse_if_match
from app.core.permissions import Permission
from app.schemas.insurance_declaration import (
    InsuranceDeclarationCreate,
    InsuranceDeclarationPage,
    InsuranceDeclarationRead,
    InsuranceDeclarationStatus,
    InsuranceDeclarationTransition,
    InsuranceDeclarationUpdate,
)
from app.services.idempotency_service import IdempotencyService
from app.services.insurance_declaration_service import InsuranceDeclarationService

router = APIRouter(prefix="/insurance-declarations", tags=["insurance"])

READ = [Depends(require(Permission.FINANCE_READ))]
WRITE = [Depends(require(Permission.FINANCE_WRITE))]
SCREENS = screens("INS-01", "SHP-03")

Service = Annotated[InsuranceDeclarationService, Depends(get_insurance_declaration_service)]
IfMatch = Annotated[str | None, Header()]


@router.get(
    "",
    response_model=InsuranceDeclarationPage,
    dependencies=READ,
    operation_id="list_insurance_declarations",
    summary="List insurance declarations",
    openapi_extra=SCREENS,
)
async def list_insurance_declarations(
    service: Service,
    q: Annotated[
        str | None, Query(max_length=100, description="Reference, buyer or certificate number.")
    ] = None,
    policy_id: uuid.UUID | None = None,
    shipment_id: uuid.UUID | None = None,
    declaration_status: Annotated[InsuranceDeclarationStatus | None, Query(alias="status")] = None,
    cursor: str | None = None,
    limit: Annotated[int | None, Query(ge=1, le=200)] = None,
) -> InsuranceDeclarationPage:
    return await service.list(
        q=q,
        policy_id=policy_id,
        shipment_id=shipment_id,
        status=declaration_status,
        cursor=cursor,
        limit=limit,
    )


@router.post(
    "",
    response_model=InsuranceDeclarationRead,
    status_code=status.HTTP_201_CREATED,
    dependencies=WRITE,
    operation_id="create_insurance_declaration",
    summary="Add an insurance declaration for a shipment",
    description=(
        "Values are computed from the policy: CIF basis (freight added for EXW, FCA, FAS, FOB),"
        " insured value with the uplift, premium with the rate and the minimum."
    ),
    openapi_extra=SCREENS,
)
async def create_insurance_declaration(
    body: InsuranceDeclarationCreate,
    request: Request,
    response: Response,
    service: Service,
    idempotency: Annotated[IdempotencyService, Depends(get_idempotency_service)],
    idempotency_key: Annotated[str | None, Header()] = None,
) -> InsuranceDeclarationRead:
    declaration = await idempotency.run(
        idempotency_key,
        method="POST",
        path=request.url.path,
        body=body,
        status=status.HTTP_201_CREATED,
        call=lambda: service.create(body),
        model=InsuranceDeclarationRead,
    )
    response.headers["ETag"] = etag_for(declaration.version)
    return declaration


@router.get(
    "/{declaration_id}",
    response_model=InsuranceDeclarationRead,
    dependencies=READ,
    operation_id="get_insurance_declaration",
    summary="Get an insurance declaration",
    openapi_extra=SCREENS,
)
async def get_insurance_declaration(
    declaration_id: uuid.UUID, response: Response, service: Service
) -> InsuranceDeclarationRead:
    declaration = await service.get(declaration_id)
    response.headers["ETag"] = etag_for(declaration.version)
    return declaration


@router.patch(
    "/{declaration_id}",
    response_model=InsuranceDeclarationRead,
    dependencies=WRITE,
    operation_id="update_insurance_declaration",
    summary="Change a draft insurance declaration",
    openapi_extra=SCREENS,
)
async def update_insurance_declaration(
    declaration_id: uuid.UUID,
    body: InsuranceDeclarationUpdate,
    response: Response,
    service: Service,
    if_match: IfMatch = None,
) -> InsuranceDeclarationRead:
    declaration = await service.update(
        declaration_id, body, expected_version=parse_if_match(if_match)
    )
    response.headers["ETag"] = etag_for(declaration.version)
    return declaration


@router.post(
    "/{declaration_id}/transitions",
    response_model=InsuranceDeclarationRead,
    dependencies=WRITE,
    operation_id="transition_insurance_declaration",
    summary="Record a declaration as declared, certified or cancelled",
    description=(
        "`declared` records that you declared to the insurer (EximFlow sends nothing) and stamps"
        " the time and person; `certified` needs the certificate number the insurer issued;"
        " `cancelled` needs a reason. A certified or cancelled declaration is final."
    ),
    openapi_extra=SCREENS,
)
async def transition_insurance_declaration(
    declaration_id: uuid.UUID,
    body: InsuranceDeclarationTransition,
    response: Response,
    service: Service,
    if_match: IfMatch = None,
) -> InsuranceDeclarationRead:
    declaration = await service.transition(
        declaration_id, body, expected_version=parse_if_match(if_match)
    )
    response.headers["ETag"] = etag_for(declaration.version)
    return declaration


@router.delete(
    "/{declaration_id}",
    status_code=status.HTTP_204_NO_CONTENT,
    dependencies=WRITE,
    operation_id="archive_insurance_declaration",
    summary="Archive a draft or cancelled insurance declaration",
    openapi_extra=SCREENS,
)
async def archive_insurance_declaration(
    declaration_id: uuid.UUID, service: Service, if_match: IfMatch = None
) -> None:
    await service.archive(declaration_id, expected_version=parse_if_match(if_match))


# Where app/api/v1/router.py includes this module's routers (#799).
ROUTER_ORDER: Final[int] = 1700

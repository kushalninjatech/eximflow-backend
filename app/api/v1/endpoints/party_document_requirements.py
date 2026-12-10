"""Per-buyer document rules (PTY-03f, PTY-08; ADR 0093). Thin: the service validates, audits on the
party, and refreshes the customer's open shipments' checklists after every change. `DELETE`
archives (ADR 0074); `PATCH`/`DELETE` need `If-Match` (the rule's ETag)."""

from __future__ import annotations

import uuid
from typing import Annotated, Final

from fastapi import APIRouter, Depends, Header, Query, Request, Response, status

from app.api.deps import (
    get_idempotency_service,
    get_party_document_requirement_service,
    require,
)
from app.api.screens import screens
from app.core.http import etag_for, parse_if_match
from app.core.permissions import Permission
from app.schemas.shipment_execution import (
    PartyDocumentRequirementCreate,
    PartyDocumentRequirementRead,
    PartyDocumentRequirementUpdate,
    PartyDocumentRequirementWrite,
)
from app.services.idempotency_service import IdempotencyService
from app.services.party_document_requirement_service import PartyDocumentRequirementService

router = APIRouter(prefix="/parties", tags=["parties"])

READ = [Depends(require(Permission.MASTER_READ))]
WRITE = [Depends(require(Permission.MASTER_WRITE))]
Service = Annotated[
    PartyDocumentRequirementService, Depends(get_party_document_requirement_service)
]
IfMatch = Annotated[str | None, Header()]


@router.get(
    "/{party_id}/document-requirements",
    response_model=list[PartyDocumentRequirementRead],
    dependencies=READ,
    summary="The customer's document rules",
    openapi_extra=screens("PTY-03f", "PTY-08"),
)
async def list_party_document_requirements(
    party_id: uuid.UUID,
    service: Service,
    include_archived: Annotated[
        bool, Query(description="Show archived rules too (workspace admins).")
    ] = False,
) -> list[PartyDocumentRequirementRead]:
    return await service.list(party_id, include_archived=include_archived)


@router.post(
    "/{party_id}/document-requirements",
    response_model=PartyDocumentRequirementWrite,
    status_code=status.HTTP_201_CREATED,
    dependencies=WRITE,
    summary="Add a document rule for this customer",
    description=(
        "One live rule per document type. The customer's open shipments recompute their"
        " required documents (`shipments_refreshed` counts those that changed)."
    ),
    openapi_extra=screens("PTY-03f", "PTY-08"),
)
async def create_party_document_requirement(
    party_id: uuid.UUID,
    body: PartyDocumentRequirementCreate,
    request: Request,
    response: Response,
    service: Service,
    idempotency: Annotated[IdempotencyService, Depends(get_idempotency_service)],
    idempotency_key: Annotated[str | None, Header()] = None,
) -> PartyDocumentRequirementWrite:
    result = await idempotency.run(
        idempotency_key,
        method="POST",
        path=request.url.path,
        body=body,
        status=status.HTTP_201_CREATED,
        call=lambda: service.create(party_id, body),
        model=PartyDocumentRequirementWrite,
    )
    response.headers["ETag"] = etag_for(result.rule.version)
    return result


@router.patch(
    "/{party_id}/document-requirements/{document_requirement_id}",
    response_model=PartyDocumentRequirementWrite,
    dependencies=WRITE,
    summary="Change a document rule",
    openapi_extra=screens("PTY-03f", "PTY-08"),
)
async def update_party_document_requirement(
    party_id: uuid.UUID,
    document_requirement_id: uuid.UUID,
    body: PartyDocumentRequirementUpdate,
    response: Response,
    service: Service,
    if_match: IfMatch = None,
) -> PartyDocumentRequirementWrite:
    result = await service.update(
        party_id, document_requirement_id, body, expected_version=parse_if_match(if_match)
    )
    response.headers["ETag"] = etag_for(result.rule.version)
    return result


@router.delete(
    "/{party_id}/document-requirements/{document_requirement_id}",
    status_code=status.HTTP_204_NO_CONTENT,
    dependencies=WRITE,
    summary="Archive a document rule",
    openapi_extra=screens("PTY-03f", "PTY-08"),
)
async def delete_party_document_requirement(
    party_id: uuid.UUID,
    document_requirement_id: uuid.UUID,
    service: Service,
    if_match: IfMatch = None,
) -> None:
    await service.archive(
        party_id, document_requirement_id, expected_version=parse_if_match(if_match)
    )


# Where app/api/v1/router.py includes this module's routers (#799).
ROUTER_ORDER: Final[int] = 170

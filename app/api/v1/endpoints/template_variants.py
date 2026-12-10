"""Per-buyer template variants (TPL-03, ADR 0358) — thin.

Reads need `trade:read`; writes are workspace settings (`settings:manage`). Writes to an existing
variant take `If-Match`; creating takes an optional `Idempotency-Key`.
"""

from __future__ import annotations

import uuid
from typing import Annotated, Final

from fastapi import APIRouter, Depends, Header, Query, Request, Response, status

from app.api.deps import get_idempotency_service, get_template_buyer_variant_service, require
from app.api.screens import screens
from app.core.compose_constants import ComposeDocType
from app.core.http import etag_for, parse_if_match
from app.core.permissions import Permission
from app.schemas.template_buyer_variant import (
    TemplateVariantCreate,
    TemplateVariantRead,
    TemplateVariantUpdate,
)
from app.services.idempotency_service import IdempotencyService
from app.services.template_buyer_variant_service import TemplateBuyerVariantService

router = APIRouter(prefix="/templates/{doc_type}/variants", tags=["documents"])

READ = [Depends(require(Permission.TRADE_READ))]
WRITE = [Depends(require(Permission.SETTINGS_MANAGE))]
SCREENS = screens("TPL-03")  # the plan maps this row to TPL-03 only

Service = Annotated[TemplateBuyerVariantService, Depends(get_template_buyer_variant_service)]


@router.get(
    "",
    response_model=list[TemplateVariantRead],
    dependencies=READ,
    summary="A document type's buyer variants",
    openapi_extra=SCREENS,
)
async def list_template_variants(
    doc_type: ComposeDocType,
    service: Service,
    party_id: Annotated[uuid.UUID | None, Query(description="Only this buyer's variant.")] = None,
    include_archived: Annotated[
        bool, Query(description="Also list archived variants (workspace admins).")
    ] = False,
) -> list[TemplateVariantRead]:
    return await service.list(doc_type, party_id=party_id, include_archived=include_archived)


@router.post(
    "",
    response_model=TemplateVariantRead,
    status_code=status.HTTP_201_CREATED,
    dependencies=WRITE,
    summary="Record a buyer's choices for a document type",
    openapi_extra=SCREENS,
)
async def create_template_variant(
    doc_type: ComposeDocType,
    body: TemplateVariantCreate,
    request: Request,
    response: Response,
    service: Service,
    idempotency_key: Annotated[str | None, Header()] = None,
    idempotency: IdempotencyService = Depends(get_idempotency_service),
) -> TemplateVariantRead:
    created = await idempotency.run(
        idempotency_key,
        method="POST",
        path=request.url.path,
        body=body,
        status=status.HTTP_201_CREATED,
        call=lambda: service.create(doc_type, body),
        model=TemplateVariantRead,
        reload=service.get_by_id,
    )
    response.headers["ETag"] = etag_for(created.version)
    return created


@router.patch(
    "/{variant_id}",
    response_model=TemplateVariantRead,
    dependencies=WRITE,
    summary="Change a buyer variant's language, template, switches, wording or notes",
    openapi_extra=SCREENS,
)
async def update_template_variant(
    doc_type: ComposeDocType,
    variant_id: uuid.UUID,
    body: TemplateVariantUpdate,
    response: Response,
    service: Service,
    if_match: Annotated[str | None, Header()] = None,
) -> TemplateVariantRead:
    updated = await service.update(
        doc_type, variant_id, body, expected_version=parse_if_match(if_match)
    )
    response.headers["ETag"] = etag_for(updated.version)
    return updated


@router.delete(
    "/{variant_id}",
    status_code=status.HTTP_204_NO_CONTENT,
    dependencies=WRITE,
    summary="Archive a buyer variant (a new one can then be created)",
    openapi_extra=SCREENS,
)
async def archive_template_variant(
    doc_type: ComposeDocType,
    variant_id: uuid.UUID,
    service: Service,
    if_match: Annotated[str | None, Header()] = None,
) -> Response:
    await service.archive(doc_type, variant_id, expected_version=parse_if_match(if_match))
    return Response(status_code=status.HTTP_204_NO_CONTENT)


# Where app/api/v1/router.py includes this module's routers (#799).
ROUTER_ORDER: Final[int] = 1110

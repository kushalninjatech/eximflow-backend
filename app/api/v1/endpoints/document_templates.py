"""Document templates per workspace — admin only (`settings:manage`). Thin (ADR 0052).

Writes take `If-Match` (the template's ETag). A template is test-rendered against synthetic data
before it is saved; `POST /preview` does the same without saving.
"""

from __future__ import annotations

import uuid
from typing import Annotated, Final

from fastapi import APIRouter, Depends, Header, Query, Response, status
from fastapi.responses import HTMLResponse

from app.api.deps import get_current_user, get_document_template_service, require
from app.api.screens import screens
from app.api.v1.endpoints.compose import html_response
from app.core.compose_constants import ComposeDocType
from app.core.http import etag_for, parse_if_match
from app.core.permissions import Permission
from app.schemas.auth import CurrentUser
from app.schemas.compose import (
    BuiltinTemplateRead,
    DocumentTemplateCreate,
    DocumentTemplatePage,
    DocumentTemplateRead,
    DocumentTemplateUpdate,
    TemplatePreviewRequest,
)
from app.schemas.template_layout import TemplateLayoutSchemaRead
from app.services.document_template_service import DocumentTemplateService
from app.services.record_support import ensure_can_see_archived

router = APIRouter(
    prefix="/document-templates",
    tags=["document drafting"],
    dependencies=[Depends(require(Permission.SETTINGS_MANAGE))],
)


@router.get("", response_model=DocumentTemplatePage, openapi_extra=screens("TPL-01", "TPL-02"))
async def list_templates(
    type: ComposeDocType | None = None,
    include_archived: Annotated[
        bool, Query(description="Also list archived templates (workspace admins).")
    ] = False,
    cursor: str | None = None,
    limit: Annotated[int | None, Query(ge=1, le=200)] = None,
    current: CurrentUser = Depends(get_current_user),
    service: DocumentTemplateService = Depends(get_document_template_service),
) -> DocumentTemplatePage:
    ensure_can_see_archived(current.permissions, include_archived)
    return await service.search(
        document_type_code=type, include_archived=include_archived, cursor=cursor, limit=limit
    )


@router.get(
    "/builtin", response_model=list[BuiltinTemplateRead], openapi_extra=screens("TPL-01", "TPL-02")
)
async def list_builtin_templates(
    service: DocumentTemplateService = Depends(get_document_template_service),
) -> list[BuiltinTemplateRead]:
    """The defaults EximFlow uses when a workspace has no template of its own."""
    return service.builtins()


# --- #333 layouts
@router.get(
    "/layout-schema",
    response_model=TemplateLayoutSchemaRead,
    operation_id="get_template_layout_schema",
    openapi_extra=screens("TPL-01", "TPL-02", "TPL-04"),
)
async def get_template_layout_schema(
    service: DocumentTemplateService = Depends(get_document_template_service),
) -> TemplateLayoutSchemaRead:
    """Every block kind the designer offers, the values each may print and their default labels."""
    return service.layout_schema()


# --- end #333
@router.post(
    "/preview",
    response_class=HTMLResponse,
    responses={200: {"content": {"text/html": {}}}},
    openapi_extra=screens("TPL-01", "TPL-02"),
)
async def preview_template(
    data: TemplatePreviewRequest,
    service: DocumentTemplateService = Depends(get_document_template_service),
) -> HTMLResponse:
    return html_response(service.preview(data))


@router.post(
    "",
    response_model=DocumentTemplateRead,
    status_code=status.HTTP_201_CREATED,
    openapi_extra=screens("TPL-01", "TPL-02"),
)
async def create_template(
    data: DocumentTemplateCreate,
    response: Response,
    service: DocumentTemplateService = Depends(get_document_template_service),
) -> DocumentTemplateRead:
    created = await service.create(data)
    response.headers["ETag"] = etag_for(created.version)
    return created


@router.get(
    "/{document_template_id}",
    response_model=DocumentTemplateRead,
    openapi_extra=screens("TPL-01", "TPL-02"),
)
async def get_template(
    document_template_id: uuid.UUID,
    response: Response,
    service: DocumentTemplateService = Depends(get_document_template_service),
) -> DocumentTemplateRead:
    found = await service.get(document_template_id)
    response.headers["ETag"] = etag_for(found.version)
    return found


@router.patch(
    "/{document_template_id}",
    response_model=DocumentTemplateRead,
    openapi_extra=screens("TPL-01", "TPL-02"),
)
async def update_template(
    document_template_id: uuid.UUID,
    data: DocumentTemplateUpdate,
    response: Response,
    if_match: Annotated[str | None, Header()] = None,
    service: DocumentTemplateService = Depends(get_document_template_service),
) -> DocumentTemplateRead:
    updated = await service.update(
        document_template_id, data, expected_version=parse_if_match(if_match)
    )
    response.headers["ETag"] = etag_for(updated.version)
    return updated


@router.delete(
    "/{document_template_id}",
    status_code=status.HTTP_204_NO_CONTENT,
    openapi_extra=screens("TPL-01", "TPL-02"),
)
async def delete_template(
    document_template_id: uuid.UUID,
    if_match: Annotated[str | None, Header()] = None,
    service: DocumentTemplateService = Depends(get_document_template_service),
) -> Response:
    await service.delete(document_template_id, expected_version=parse_if_match(if_match))
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.post(
    "/{document_template_id}/restore",
    response_model=DocumentTemplateRead,
    summary="Restore an archived template",
    openapi_extra=screens("TPL-01", "TPL-02"),
)
async def restore_template(
    document_template_id: uuid.UUID,
    response: Response,
    service: DocumentTemplateService = Depends(get_document_template_service),
) -> DocumentTemplateRead:
    template = await service.restore(document_template_id)
    response.headers["ETag"] = etag_for(template.version)
    return template


# Where app/api/v1/router.py includes this module's routers (#799).
ROUTER_ORDER: Final[int] = 280

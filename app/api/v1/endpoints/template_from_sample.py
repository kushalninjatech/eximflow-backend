"""Template from a sample (#662, ADR 0712; screens TPL-01, TPL-04) — thin.

`POST /document-templates/from-sample` drafts an inactive designer template from one uploaded
sample (409 `ai_feature_disabled` while the `form_drafts` switch is off); the person finishes it
in the designer and switches it on there (the manual twin).
`GET …/from-sample/{template_sample_run_id}` reads the run again with the values the draft could
not map. Both need `settings:manage`.
"""

from __future__ import annotations

import uuid
from typing import Annotated, Final

from fastapi import APIRouter, Depends, Header, Request, status

from app.api.deps import get_idempotency_service, require, require_ai
from app.api.deps.template_from_sample import get_template_sample_service
from app.api.screens import screens
from app.core.ai_features import AIFeature
from app.core.permissions import Permission
from app.schemas.template_sample import TemplateFromSampleCreate, TemplateSampleRunRead
from app.services.idempotency_service import IdempotencyService
from app.services.template_sample_service import TemplateSampleService

router = APIRouter(
    prefix="/document-templates/from-sample",
    tags=["document drafting"],
    dependencies=[Depends(require(Permission.SETTINGS_MANAGE))],
)
Service = Annotated[TemplateSampleService, Depends(get_template_sample_service)]


@router.post(
    "",
    operation_id="create_template_from_sample",
    response_model=TemplateSampleRunRead,
    status_code=status.HTTP_201_CREATED,
    dependencies=[Depends(require_ai(AIFeature.FORM_DRAFTS))],
    summary="Draft an inactive designer template from an uploaded sample with AI",
    openapi_extra=screens("TPL-01", "TPL-04"),
)
async def create_template_from_sample(
    body: TemplateFromSampleCreate,
    request: Request,
    service: Service,
    idempotency: IdempotencyService = Depends(get_idempotency_service),
    idempotency_key: Annotated[str | None, Header()] = None,
) -> TemplateSampleRunRead:
    """The sample is a PDF, scan or photo (rendered, at most 10 pages) or a Word or Excel file.
    Labels follow the sample's wording; every value maps to one of the designer's fields, and
    what can't be mapped is listed in `unmapped`. Fields the document must print are added with
    their default labels (`added_items`). The template is saved switched off. 404 document,
    409 `ai_feature_disabled` / `document_not_ready`, 422 `sample_format_unsupported` /
    `sample_too_long` / `draft_failed` (with `run_id`), 503 `draft_deferred`."""
    return await idempotency.run(
        idempotency_key,
        method="POST",
        path=request.url.path,
        body=body,
        status=status.HTTP_201_CREATED,
        call=lambda: service.create(body),
        model=TemplateSampleRunRead,
        reload=service.get,
    )


@router.get(
    "/{template_sample_run_id}",
    operation_id="get_template_sample_run",
    response_model=TemplateSampleRunRead,
    summary="A template drafted from a sample, with what it could not map",
    openapi_extra=screens("TPL-01", "TPL-04"),
)
async def get_template_sample_run(
    template_sample_run_id: uuid.UUID, service: Service
) -> TemplateSampleRunRead:
    return await service.get(template_sample_run_id)


# Before `document_templates` (280), so `/document-templates/from-sample…` matches here before any
# `/document-templates/{document_template_id}` route (#799 discovery order).
ROUTER_ORDER: Final[int] = 279

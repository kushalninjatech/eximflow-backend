"""Template candidates of an onboarding import (IMX-05, ADR 0724, #692) — thin. The frontend
downloads the sample through `GET /onboarding-imports/{id}/files/{file_id}/content` and hands
it to template from a sample."""

from __future__ import annotations

import uuid
from typing import Any

from fastapi import APIRouter, Depends

from app.api.deps import DB, require
from app.api.screens import screens
from app.core.permissions import Permission
from app.schemas.onboarding_templates import TemplateCandidateRead, TemplateCandidates
from app.services.onboarding.templates import TemplateCandidateService

router = APIRouter(prefix="/onboarding-imports", tags=["onboarding import"])


def get_template_candidate_service(db: Any = DB) -> TemplateCandidateService:
    return TemplateCandidateService.on(db)


@router.get(
    "/{onboarding_import_id}/template-candidates",
    response_model=TemplateCandidates,
    dependencies=[Depends(require(Permission.MASTER_WRITE))],
    openapi_extra=screens("IMX-05"),
    summary="Documents of an import that look like templates",
)
async def list_template_candidates(
    onboarding_import_id: uuid.UUID,
    service: TemplateCandidateService = Depends(get_template_candidate_service),
) -> TemplateCandidates:
    """For each kind of document the customer issues (invoice, proforma, packing list, quotation,
    certificate of origin) found at least twice among the read PDFs, the file to hand to
    template from a sample. Empty while nothing qualifies (or AI reading was off)."""
    found = await service.candidates(onboarding_import_id)
    return TemplateCandidates(
        items=[
            TemplateCandidateRead(
                doc_type=c.doc_type,
                files=c.files,
                sample_file_id=c.sample.id,
                filename=c.sample.filename,
                page_count=c.sample.page_count or 0,
            )
            for c in found
        ]
    )

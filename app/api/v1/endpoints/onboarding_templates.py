"""Template candidates of an onboarding import (IMX-05, ADR 0724, #692) — thin. The frontend
downloads the sample through `GET /onboarding-imports/{id}/files/{file_id}/content` and hands
it to template from a sample."""

from __future__ import annotations

import uuid
from typing import Final

from fastapi import APIRouter, Depends

from app.api.deps import get_template_candidate_service, require
from app.api.screens import screens
from app.core.permissions import Permission
from app.schemas.onboarding_templates import TemplateCandidates
from app.services.onboarding.templates import TemplateCandidateService

router = APIRouter(prefix="/onboarding-imports", tags=["onboarding import"])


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
    return TemplateCandidates(items=await service.candidates(onboarding_import_id))


# Where app/api/v1/router.py includes this module's routers (#799).
ROUTER_ORDER: Final[int] = 1800

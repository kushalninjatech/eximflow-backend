"""#681 reissue (ADR 0711)

Moved from `app/api/deps.py` by #799; unchanged."""

from __future__ import annotations

from fastapi import Depends

from app.api.deps.base import get_compose_repositories, get_compose_service, get_tenant_context
from app.api.deps.document_sets import get_document_set_service
from app.core.tenancy import TenantContext
from app.repositories.compose import ComposeRepositories
from app.services.compose_service import ComposeService
from app.services.document_reissue_service import DocumentReissueService
from app.services.document_set_service import DocumentSetService


def get_document_reissue_service(
    ctx: TenantContext = Depends(get_tenant_context),
    repos: ComposeRepositories = Depends(get_compose_repositories),
    compose: ComposeService = Depends(get_compose_service),
    sets: DocumentSetService = Depends(get_document_set_service),
) -> DocumentReissueService:
    """Reissue one document, or the out-of-date documents of a set, through compose."""
    return DocumentReissueService(ctx, repos, compose=compose, sets=sets)

"""#662 template from a sample."""

from __future__ import annotations

from fastapi import Depends

from app.ai.readers.template_sample import TemplateSampleReader
from app.ai.router.router import ModelRouter
from app.api.deps.base import (
    get_ai_router,
    get_object_storage,
    get_session_factory,
    get_tenant_context,
)
from app.clients.storage.base import ObjectStorage
from app.core.config import get_settings
from app.core.tenancy import TenantContext
from app.db.session import DbSession, SessionMaker
from app.repositories.compose import ComposeRepositories
from app.services.document_template_service import DocumentTemplateService
from app.services.template_sample_service import TemplateSampleService


def get_template_sample_service(
    ctx: TenantContext = Depends(get_tenant_context),
    sessions: SessionMaker = Depends(get_session_factory),
    storage: ObjectStorage = Depends(get_object_storage),
    router: ModelRouter = Depends(get_ai_router),
) -> TemplateSampleService:
    """Opens its own short transactions: none is held across the model call."""

    def templates(s: DbSession) -> DocumentTemplateService:
        return DocumentTemplateService(
            ctx, ComposeRepositories.on(s), logo_max_bytes=get_settings().compose_logo_max_bytes
        )

    return TemplateSampleService(
        ctx,
        sessions,
        storage=storage,
        reader=TemplateSampleReader(router),
        templates=templates,
    )

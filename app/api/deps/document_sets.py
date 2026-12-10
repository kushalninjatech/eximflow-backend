"""#285 document sets (ADR 0357)

Moved from `app/api/deps.py` by #799; unchanged."""

from __future__ import annotations

from fastapi import Depends
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps.base import (
    DB,
    get_current_user,
    get_document_service,
    get_message_service,
    get_object_storage,
    get_pdf,
    get_tenant_context,
)
from app.clients.pdf.base import PdfRenderer
from app.clients.rendering.base import DocumentRenderer
from app.clients.rendering.factory import get_renderer
from app.clients.storage.base import ObjectStorage
from app.core.access_policy import cost_documents_visible
from app.core.tenancy import TenantContext
from app.repositories.activity import AuditRepository, EventRepository
from app.repositories.document_set import DocumentSetRepository
from app.schemas.auth import CurrentUser
from app.services.document_service import DocumentService
from app.services.document_set_service import (
    DocumentSetRepositories,
    DocumentSetService,
)
from app.services.message_service import MessageService


def get_document_renderer() -> DocumentRenderer:
    """The rendering port (PDFium); overridden in tests."""
    return get_renderer()


def get_document_set_service(
    db: AsyncSession = DB,
    ctx: TenantContext = Depends(get_tenant_context),
    documents: DocumentService = Depends(get_document_service),
    storage: ObjectStorage = Depends(get_object_storage),
    renderer: DocumentRenderer = Depends(get_document_renderer),
    pdf: PdfRenderer = Depends(get_pdf),
    messages: MessageService = Depends(get_message_service),
    current: CurrentUser = Depends(get_current_user),
) -> DocumentSetService:
    """Document sets: merge through the rendering port, send through messages (ADR 0357).
    Items that show supplier costs stay out of reads for roles that may not see them (ADR 0025)."""
    return DocumentSetService(
        ctx,
        DocumentSetRepositories(
            sets=DocumentSetRepository(db), audit=AuditRepository(db), events=EventRepository(db)
        ),
        documents=documents,
        storage=storage,
        renderer=renderer,
        pdf=pdf,
        messages=messages,
        costs_visible=cost_documents_visible(current.policy),
    )

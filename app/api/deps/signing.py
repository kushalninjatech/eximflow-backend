"""#331 signing (ADR 0362)

Moved from `app/api/deps.py` by #799; unchanged."""

from __future__ import annotations

from collections.abc import Callable

from fastapi import Depends
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps.base import (
    DB,
    get_current_user,
    get_object_storage,
    get_queue,
    get_tenant_context,
)
from app.clients.queue.base import TaskQueue
from app.clients.signing.base import PdfSigner
from app.clients.signing.factory import get_pdf_signer
from app.clients.storage.base import ObjectStorage
from app.core.access_policy import cost_documents_visible
from app.core.tenancy import TenantContext
from app.repositories.activity import AuditRepository, EventRepository
from app.repositories.cost_documents import CostDocumentRepository
from app.repositories.document import DocumentRepository
from app.repositories.identity import TenantRepository
from app.repositories.signing_certificate import (
    SignedVersionRepository,
    SigningCertificateRepository,
)
from app.schemas.auth import CurrentUser
from app.services.signing_service import SigningRepositories, SigningService


def get_pdf_signer_factory() -> Callable[[], PdfSigner]:
    """How the signer is built (lazily, on first use). Overridden in tests."""
    return get_pdf_signer


def get_signing_service(
    db: AsyncSession = DB,
    ctx: TenantContext = Depends(get_tenant_context),
    storage: ObjectStorage = Depends(get_object_storage),
    queue: TaskQueue = Depends(get_queue),
    signer: Callable[[], PdfSigner] = Depends(get_pdf_signer_factory),
    current: CurrentUser = Depends(get_current_user),
) -> SigningService:
    """Signing certificates, signing on finalise and signature reports (ADR 0362)."""
    return SigningService(
        ctx,
        SigningRepositories(
            certificates=SigningCertificateRepository(db),
            documents=DocumentRepository(db),
            tenants=TenantRepository(db),
            audit=AuditRepository(db),
            events=EventRepository(db),
            costs=CostDocumentRepository(db),
            signed_versions=SignedVersionRepository(db),
        ),
        storage=storage,
        queue=queue,
        signer=signer,
        costs_visible=cost_documents_visible(current.policy),
    )

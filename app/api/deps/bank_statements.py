"""#258 bank statements as records (ADR 0374): the service and its collaborators."""

from __future__ import annotations

from collections.abc import Awaitable, Callable
from datetime import timedelta

from fastapi import Depends
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps.base import (
    DB,
    get_current_user,
    get_document_service,
    get_numbering_service,
    get_object_storage,
    get_queue,
    get_tenant_context,
    get_upload_scanner,
)
from app.core.access_policy import SensitiveResource, payables_visible
from app.core.config import get_settings
from app.core.tenancy import TenantContext
from app.repositories.activity import AuditRepository, EventRepository
from app.repositories.bank_statement import BankStatementRepository
from app.repositories.document import DocumentRepositories
from app.schemas.auth import CurrentUser
from app.services.bank_statement_service import BankStatementService
from app.services.document_service import DocumentService, DocumentSettings


async def get_bank_statement_service(
    db: AsyncSession = DB,
    ctx: TenantContext = Depends(get_tenant_context),
    current: CurrentUser = Depends(get_current_user),
    documents: DocumentService = Depends(get_document_service),
) -> BankStatementService:
    """Statements are finance data; matching reads supplier payments, so it needs the cost and
    supplier visibility payments out need (ADR 0025, 0145)."""
    return BankStatementService(
        ctx,
        BankStatementRepository(db),
        documents,
        await get_numbering_service(db, ctx),
        AuditRepository(db),
        EventRepository(db),
        costs_visible=payables_visible(current.policy, SensitiveResource.OUTGOING_PAYMENT),
    )


def bank_statement_factory(
    db: AsyncSession, ctx: TenantContext
) -> Callable[[], Awaitable[BankStatementService]]:
    """What `PaymentService` calls to keep an import's statement (`POST /payments/statements`).
    That route's own dependencies stay as they were: the document service is assembled here from
    the same providers `get_document_service` uses, and built only when a file is imported."""

    async def build() -> BankStatementService:
        documents = DocumentService(
            ctx,
            DocumentRepositories.for_session(db),
            get_object_storage(),
            get_upload_scanner(),
            get_queue(),
            DocumentSettings(
                max_bytes=get_settings().document_max_bytes,
                signed_url_ttl=timedelta(seconds=get_settings().document_signed_url_ttl_s),
                api_prefix=get_settings().api_v1_prefix,
            ),
        )
        return BankStatementService(
            ctx,
            BankStatementRepository(db),
            documents,
            await get_numbering_service(db, ctx),
            AuditRepository(db),
            EventRepository(db),
            # Keeping a statement shows no supplier payments.
            costs_visible=True,
        )

    return build

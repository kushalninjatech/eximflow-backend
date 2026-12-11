"""#258 bank statements as records (ADR 0374): the service and its collaborators."""

from __future__ import annotations

from fastapi import Depends
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps.base import (
    DB,
    get_current_user,
    get_document_service,
    get_numbering_service,
    get_tenant_context,
)
from app.core.access_policy import SensitiveResource, payables_visible
from app.core.tenancy import TenantContext
from app.repositories.activity import AuditRepository, EventRepository
from app.repositories.bank_statement import BankStatementRepository
from app.schemas.auth import CurrentUser
from app.services.bank_statement_service import BankStatementService
from app.services.document_service import DocumentService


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

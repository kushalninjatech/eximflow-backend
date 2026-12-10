"""#318 claims (ADR 0378)

Moved from `app/api/deps.py` by #799; unchanged."""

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
from app.core.access_policy import (
    FieldClass,
    SensitiveResource,
    cost_documents_visible,
    field_visible,
)
from app.core.tenancy import TenantContext
from app.repositories.activity import AuditRepository, EventRepository
from app.repositories.claim import ClaimRepository
from app.repositories.payments import FxRateRepository
from app.repositories.reliability import TimerRepository
from app.schemas.auth import CurrentUser
from app.services.claim_service import ClaimRepositories, ClaimService
from app.services.document_service import DocumentService


async def get_claim_service(
    db: AsyncSession = DB,
    ctx: TenantContext = Depends(get_tenant_context),
    current: CurrentUser = Depends(get_current_user),
    documents: DocumentService = Depends(get_document_service),  # #322: evidence files
) -> ClaimService:
    """Claims register (ADR 0378): received-claim amounts follow the margin rule (ADR 0145)."""
    return ClaimService(
        ctx,
        ClaimRepositories(
            claims=ClaimRepository(db),
            fx_rates=FxRateRepository(db),
            timers=TimerRepository(db),
            audit=AuditRepository(db),
            events=EventRepository(db),
        ),
        await get_numbering_service(db, ctx),
        documents,
        costs_visible=cost_documents_visible(current.policy),
        permissions=current.permissions,
        amounts_visible=field_visible(
            current.policy, FieldClass.MARGIN, SensitiveResource.SALES_ORDER
        ),
    )

"""#710 AI credits for the workspace

Moved from `app/api/deps.py` by #799; unchanged."""

from __future__ import annotations

from fastapi import Depends
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps.base import DB, get_current_user, get_tenant_context
from app.core.tenancy import TenantContext
from app.repositories.activity import AuditRepository, EventRepository
from app.repositories.ai_credit_reads import AICreditReadRepository
from app.repositories.ai_credits import AICreditRepository
from app.repositories.identity import TenantRepository
from app.repositories.reliability import OutboxRepository
from app.schemas.auth import CurrentUser
from app.services.ai_credit_account_service import CreditAccountService


def get_credit_account_service(
    db: AsyncSession = DB,
    ctx: TenantContext = Depends(get_tenant_context),
    current: CurrentUser = Depends(get_current_user),
) -> CreditAccountService:
    return CreditAccountService(
        ctx,
        AICreditReadRepository(db),
        AICreditRepository(db),
        TenantRepository(db),
        OutboxRepository(db),
        AuditRepository(db),
        EventRepository(db),
        member_email=current.email,
    )

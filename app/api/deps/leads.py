"""#316 leads

Moved from `app/api/deps.py` by #799; unchanged."""

from __future__ import annotations

from fastapi import Depends
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps.base import DB, get_current_user, get_session_factory, get_tenant_context
from app.core.tenancy import TenantContext
from app.db.session import SessionMaker
from app.repositories.activity import AuditRepository, EventRepository
from app.repositories.lead_source import LeadSourceRepository
from app.repositories.records import MemberDirectory
from app.schemas.auth import CurrentUser
from app.services.lead_intake_service import LeadEnquiries, LeadIntakeService
from app.services.lead_source_service import LeadSourceService


def get_lead_source_service(
    db: AsyncSession = DB,
    ctx: TenantContext = Depends(get_tenant_context),
    current: CurrentUser = Depends(get_current_user),
) -> LeadSourceService:
    return LeadSourceService(
        ctx,
        LeadSourceRepository(db),
        MemberDirectory(db),
        AuditRepository(db),
        EventRepository(db),
        permissions=current.permissions,
    )


def get_lead_intake_service(
    sessions: SessionMaker = Depends(get_session_factory),
) -> LeadIntakeService:
    """The public intake: it opens its own system and tenant sessions (webhook pattern)."""
    return LeadIntakeService(sessions)


async def lead_enquiries(db: AsyncSession, ctx: TenantContext) -> LeadEnquiries:
    """Enquiries made from leads, on the request's session (the `leads` import kind)."""
    return await LeadEnquiries.on(ctx, db)

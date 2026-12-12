"""#185 playbooks (TSK-03)

Moved from `app/api/deps.py` by #799; unchanged."""

from __future__ import annotations

from fastapi import Depends
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps.base import DB, get_current_user, get_tenant_context
from app.core.tenancy import TenantContext
from app.repositories.activity import AuditRepository, EventRepository
from app.repositories.playbook import PlaybookRepository
from app.repositories.records import MemberDirectory
from app.schemas.auth import CurrentUser
from app.services.playbook_service import PlaybookService


def get_playbook_service(
    db: AsyncSession = DB,
    ctx: TenantContext = Depends(get_tenant_context),
    current: CurrentUser = Depends(get_current_user),
) -> PlaybookService:
    return PlaybookService(
        ctx,
        PlaybookRepository(db),
        MemberDirectory(db),
        AuditRepository(db),
        EventRepository(db),
        permissions=current.permissions,
    )

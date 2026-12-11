"""#42 master lists (ADR 0255)

Moved from `app/api/deps.py` by #799; unchanged."""

from __future__ import annotations

from fastapi import Depends
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps.base import DB, get_current_user, get_tenant_context
from app.core.tenancy import TenantContext
from app.repositories.activity import AuditRepository, EventRepository
from app.repositories.master_list import (
    MasterListRepository,
    StandardCodeRepository,
)
from app.repositories.master_list_usage import MasterListUsageRepository
from app.schemas.auth import CurrentUser
from app.services.master_list_service import MasterListService


def get_master_list_service(
    db: AsyncSession = DB,
    ctx: TenantContext = Depends(get_tenant_context),
    current: CurrentUser = Depends(get_current_user),
) -> MasterListService:
    return MasterListService(
        ctx,
        entries=MasterListRepository(db),
        standards=StandardCodeRepository(db),
        audit=AuditRepository(db),
        events=EventRepository(db),
        usage=MasterListUsageRepository(db),
        permissions=current.permissions,
    )

"""#17 nav counts

Moved from `app/api/deps.py` by #799; unchanged."""

from __future__ import annotations

from fastapi import Depends
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps.base import DB, get_subject_access, get_tenant_context
from app.core.tenancy import TenantContext
from app.repositories.approval import ApprovalRepository
from app.repositories.message import MessageThreadRepository
from app.repositories.records import TaskRecordRepository
from app.services.nav_count_service import NavCountService
from app.services.subject_access import SubjectAccess


def get_nav_count_service(
    db: AsyncSession = DB,
    ctx: TenantContext = Depends(get_tenant_context),
    access: SubjectAccess = Depends(get_subject_access),
) -> NavCountService:
    return NavCountService(
        ctx,
        ApprovalRepository(db),
        MessageThreadRepository(db),
        TaskRecordRepository(db),
        access,
    )

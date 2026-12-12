"""#36 access requests

Moved from `app/api/deps.py` by #799; unchanged."""

from __future__ import annotations

from fastapi import Depends
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps.base import DB, get_current_user, get_tenant_context
from app.core.tenancy import TenantContext
from app.repositories.access_request import AccessRequestRepository
from app.repositories.activity import EventRepository
from app.repositories.records import MemberDirectory as _AccessMemberDirectory
from app.schemas.auth import CurrentUser
from app.services.access_request_service import AccessRequestService


def get_access_request_service(
    db: AsyncSession = DB,
    ctx: TenantContext = Depends(get_tenant_context),
    current: CurrentUser = Depends(get_current_user),
) -> AccessRequestService:
    """Any active member may ask for access; the requester's own membership is the subject."""
    return AccessRequestService(
        ctx,
        AccessRequestRepository(db),
        EventRepository(db),
        _AccessMemberDirectory(db),
        membership_id=current.membership_id,
    )

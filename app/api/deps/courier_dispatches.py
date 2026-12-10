"""#300 courier dispatches

Moved from `app/api/deps.py` by #799; unchanged."""

from __future__ import annotations

from fastapi import Depends
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps.base import DB, get_tenant_context
from app.core.tenancy import TenantContext
from app.repositories.activity import AuditRepository, EventRepository
from app.repositories.courier_dispatch import CourierDispatchRepository
from app.services.courier_dispatch_service import (
    CourierDispatchRepositories,
    CourierDispatchService,
)


def get_courier_dispatch_service(
    db: AsyncSession = DB, ctx: TenantContext = Depends(get_tenant_context)
) -> CourierDispatchService:
    """Courier dispatches of original documents (ADR 0357)."""
    return CourierDispatchService(
        ctx,
        CourierDispatchRepositories(
            dispatches=CourierDispatchRepository(db),
            audit=AuditRepository(db),
            events=EventRepository(db),
        ),
    )

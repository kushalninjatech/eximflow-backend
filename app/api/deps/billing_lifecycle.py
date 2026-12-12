"""#187 billing lifecycle: the subscription service on the request's tenant transaction (system
writes only; no endpoint uses it yet)."""

from __future__ import annotations

from fastapi import Depends
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps.base import DB, get_tenant_context
from app.core.tenancy import TenantContext
from app.services.billing.subscriptions import SubscriptionService


def get_subscription_service(
    db: AsyncSession = DB, ctx: TenantContext = Depends(get_tenant_context)
) -> SubscriptionService:
    return SubscriptionService.on(ctx, db)

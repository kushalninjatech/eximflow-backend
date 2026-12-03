"""Billing repositories (ADR 0435).

`BillingPlanRepository` reads the global catalogue (the app role can only SELECT it; there is no
write method on purpose). `WorkspaceSubscriptionRepository` works on the tenant's RLS session, so
every read sees only the current workspace's row; the one cross-tenant read is
`tenant_for_provider_subscription`, through a SECURITY DEFINER function that returns a tenant id
only.
"""

from __future__ import annotations

import uuid
from datetime import date

from sqlalchemy import select, text
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.billing_constants import BillingProviderKey
from app.models.billing import (
    BillingPlan,
    BillingPlanEntitlement,
    BillingPlanPrice,
    WorkspaceSubscription,
)
from app.repositories.base import BaseRepository


class BillingPlanRepository:
    """Read-only access to plans, their prices and their entitlements."""

    def __init__(self, db: AsyncSession) -> None:
        self.db = db

    async def get(self, code: str) -> BillingPlan | None:
        """The plan, archived or not (an archived plan still prices existing subscriptions)."""
        return await self.db.get(BillingPlan, code)

    async def public(self) -> list[BillingPlan]:
        """The plans a workspace may pick: public and not archived, in display order."""
        stmt = (
            select(BillingPlan)
            .where(BillingPlan.is_public.is_(True), BillingPlan.archived_at.is_(None))
            .order_by(BillingPlan.sort_order, BillingPlan.code)
        )
        return list((await self.db.execute(stmt)).scalars())

    async def price(self, code: str, currency: str, on: date) -> BillingPlanPrice | None:
        """The price in force on `on`: the row with the latest `effective_from <= on`, or None
        when the plan has no price in that currency (yet)."""
        stmt = (
            select(BillingPlanPrice)
            .where(
                BillingPlanPrice.plan_code == code,
                BillingPlanPrice.currency == currency.upper(),
                BillingPlanPrice.effective_from <= on,
            )
            .order_by(BillingPlanPrice.effective_from.desc())
            .limit(1)
        )
        return (await self.db.execute(stmt)).scalar_one_or_none()

    async def entitlements(self, code: str) -> list[BillingPlanEntitlement]:
        stmt = (
            select(BillingPlanEntitlement)
            .where(BillingPlanEntitlement.plan_code == code)
            .order_by(BillingPlanEntitlement.key)
        )
        return list((await self.db.execute(stmt)).scalars())


class WorkspaceSubscriptionRepository(BaseRepository[WorkspaceSubscription]):
    model = WorkspaceSubscription

    async def get_mine(self, *, lock: bool = False) -> WorkspaceSubscription | None:
        """The current workspace's subscription (RLS: at most one row). `lock=True` takes the row
        lock that serialises every lifecycle step for the workspace."""
        stmt = select(WorkspaceSubscription)
        if lock:
            stmt = stmt.with_for_update()
        return (await self.db.execute(stmt)).scalar_one_or_none()

    async def tenant_for_provider_subscription(
        self, provider: BillingProviderKey, provider_subscription_id: str
    ) -> uuid.UUID | None:
        """Cross-tenant lookup (SECURITY DEFINER): the workspace that owns a provider reference,
        nothing else. Works in a session with no tenant (`system_session`), which is how a
        provider webhook arrives; the caller then opens that tenant's transaction and reads the
        row with `by_provider_subscription` or `get_mine`."""
        row = await self.db.execute(
            text("SELECT tenant_for_provider_subscription(:provider, :ref)"),
            {"provider": provider.value, "ref": provider_subscription_id},
        )
        value = row.scalar_one_or_none()
        return value if isinstance(value, uuid.UUID) else None

    async def by_provider_subscription(
        self, provider: BillingProviderKey, provider_subscription_id: str
    ) -> WorkspaceSubscription | None:
        """For system code (provider webhooks) inside the tenant's transaction: RLS still applies,
        so another workspace's row is never returned. Without a tenant it finds nothing: resolve
        the tenant first with `tenant_for_provider_subscription`."""
        stmt = select(WorkspaceSubscription).where(
            WorkspaceSubscription.provider == provider.value,
            WorkspaceSubscription.provider_subscription_id == provider_subscription_id,
        )
        return (await self.db.execute(stmt)).scalar_one_or_none()

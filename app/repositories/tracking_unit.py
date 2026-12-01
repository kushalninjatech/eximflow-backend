"""Every repository the tracking, freight and exception-plan services touch, on one tenant
session, plus the context manager background jobs use to open that session."""

from __future__ import annotations

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from dataclasses import dataclass

from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.core.tenancy import TenantContext
from app.db.session import SessionFactory, tenant_session
from app.repositories.ai_feature import AIFeatureSettingRepository
from app.repositories.approval import ApprovalRepositories
from app.repositories.freight import FreightRepositories
from app.repositories.shipment import ShipmentRepositories
from app.repositories.tracking import TrackingRepositories


@dataclass(frozen=True)
class TrackingUnit:
    tracking: TrackingRepositories
    shipments: ShipmentRepositories
    approvals: ApprovalRepositories
    freight: FreightRepositories
    # The workspace's AI switches (ADR 0080): Live tracking automations read theirs here.
    features: AIFeatureSettingRepository | None = None

    @classmethod
    def on(cls, session: AsyncSession) -> TrackingUnit:
        return cls(
            tracking=TrackingRepositories.from_session(session),
            shipments=ShipmentRepositories.from_session(session),
            approvals=ApprovalRepositories.on(session),
            freight=FreightRepositories.from_session(session),
            features=AIFeatureSettingRepository(session),
        )


@asynccontextmanager
async def tracking_unit(
    ctx: TenantContext, factory: async_sessionmaker[AsyncSession] = SessionFactory
) -> AsyncIterator[TrackingUnit]:
    """One tenant transaction (commits on exit)."""
    async with tenant_session(ctx, factory) as session:
        yield TrackingUnit.on(session)

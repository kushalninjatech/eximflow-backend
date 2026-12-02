"""`ai_feature_settings`: a workspace's AI switches (ADR 0080). RLS scopes every query."""

from __future__ import annotations

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from datetime import datetime

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.core.ai_usage import features_paused_by
from app.core.tenancy import TenantContext
from app.db.session import SessionFactory, tenant_session
from app.models.ai_feature import AIFeatureSetting
from app.repositories.ai_usage import AIUsageRepository
from app.repositories.base import BaseRepository


class AIFeatureSettingRepository(BaseRepository[AIFeatureSetting]):
    model = AIFeatureSetting

    async def switches(self) -> dict[str, bool]:
        """Every switch the workspace has set: key -> on/off (one indexed query)."""
        rows = await self.db.execute(select(AIFeatureSetting.feature, AIFeatureSetting.enabled))
        return {feature: enabled for feature, enabled in rows.tuples()}

    async def paused_features(self, at: datetime) -> frozenset[str]:
        """Feature keys a used-up `pause` allowance stops right now (ADR 0214; one query)."""
        return features_paused_by(await AIUsageRepository(self.db).paused_meters(at))

    async def for_key(self, key: str, *, lock: bool = False) -> AIFeatureSetting | None:
        stmt = select(AIFeatureSetting).where(AIFeatureSetting.feature == key)
        if lock:
            stmt = stmt.with_for_update()
        return (await self.db.execute(stmt)).scalar_one_or_none()


@asynccontextmanager
async def ai_feature_settings(
    ctx: TenantContext, factory: async_sessionmaker[AsyncSession] = SessionFactory
) -> AsyncIterator[AIFeatureSettingRepository]:
    """One short tenant transaction (workers and the model router read switches through it)."""
    async with tenant_session(ctx, factory) as session:
        yield AIFeatureSettingRepository(session)

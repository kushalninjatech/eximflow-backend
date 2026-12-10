"""`ai_feature_settings`: a workspace's AI switches (ADR 0080). RLS scopes every query."""

from __future__ import annotations

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from datetime import datetime
from decimal import Decimal
from typing import Literal

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.core.ai_features import AIMode
from app.core.ai_usage import features_paused_by
from app.core.tenancy import TenantContext
from app.db.session import SessionFactory, tenant_session
from app.models.ai_credits import AICreditAccount
from app.models.ai_feature import AIFeatureSetting
from app.repositories.ai_credits import AICreditRepository
from app.repositories.ai_usage import AIUsageRepository
from app.repositories.base import BaseRepository
from app.repositories.ops_ai_override import OpsAIOverrideRepository, off_of


class AIFeatureSettingRepository(BaseRepository[AIFeatureSetting]):
    model = AIFeatureSetting

    async def switches(self) -> dict[str, bool]:
        """Every switch the workspace has set: key -> on/off (one indexed query)."""
        return (await self.state())[0]

    async def state(self) -> tuple[dict[str, bool], dict[str, AIMode]]:
        """Every switch and every mode the workspace has set (one indexed query): key -> on/off,
        and key -> mode for rows that carry one (ADR 0212)."""
        rows = await self.db.execute(
            select(AIFeatureSetting.feature, AIFeatureSetting.enabled, AIFeatureSetting.mode)
        )
        switches: dict[str, bool] = {}
        modes: dict[str, AIMode] = {}
        for feature, enabled, mode in rows:
            switches[feature] = enabled
            if mode is not None:
                modes[feature] = AIMode(mode)
        return switches, modes

    async def paused_features(self, at: datetime) -> frozenset[str]:
        """Feature keys a used-up `pause` allowance stops right now (ADR 0214; one query)."""
        return features_paused_by(await AIUsageRepository(self.db).paused_meters(at))

    async def credit_account(self) -> AICreditAccount | None:
        """The workspace's AI credit account (none: not on credits, nothing pauses on credits,
        #709). One indexed read, no lock."""
        return await AICreditRepository(self.db).account()

    async def cycle_credit_usage(self, since: datetime) -> Decimal:
        """This cycle's AI credit usage, charged plus unfunded (#709's runaway cap)."""
        return await AICreditRepository(self.db).cycle_usage(since)

    async def platform_off(self) -> frozenset[str] | Literal["all"]:
        """What EximFlow turned off for this workspace from `/ops/v1` (#716, ADR 0706): `"all"`,
        the feature keys, or nothing. Reads the row of the session's tenant (`app.tenant_id`);
        one primary-key read, no lock."""
        return off_of(await OpsAIOverrideRepository(self.db).current())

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

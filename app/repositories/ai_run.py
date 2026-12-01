"""Repositories for `ai_runs` and `llm_calls`. RLS scopes every query to the session's tenant."""

from __future__ import annotations

import uuid
from collections.abc import AsyncIterator, Sequence
from contextlib import asynccontextmanager
from dataclasses import dataclass
from datetime import date

from sqlalchemy import select, text, update
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.core.constants import AIRunStatus
from app.core.tenancy import TenantContext
from app.db.session import SessionFactory, tenant_session
from app.models.ai_run import AIRun, LLMCall
from app.repositories.ai_feature import AIFeatureSettingRepository
from app.repositories.base import BaseRepository
from app.schemas.ai_run import AIRunCreate, AIRunFinish, AIRunRef, LLMCallCreate


class AIRunRepository(BaseRepository[AIRun]):
    model = AIRun

    async def create(self, data: AIRunCreate, tenant_id: uuid.UUID) -> AIRun:
        # tenant_id must equal the session's tenant, or the RLS WITH CHECK rejects the insert.
        return await self.add(AIRun(tenant_id=tenant_id, **data.model_dump()))

    async def get_ref(self, ref: AIRunRef) -> AIRun | None:
        return await self.db.get(AIRun, (ref.id, ref.created_at))

    async def get_by_id(self, run_id: uuid.UUID) -> AIRun | None:
        result = await self.db.execute(select(AIRun).where(AIRun.id == run_id))
        return result.scalar_one_or_none()

    async def finish(self, ref: AIRunRef, data: AIRunFinish, *, only_running: bool = False) -> bool:
        """Write the outcome. `only_running` makes it a claim: rows already finished stay as they
        are and False comes back (a second collector of the same batch)."""
        values = data.model_dump()
        values["status"] = data.status.value
        stmt = update(AIRun).where(AIRun.id == ref.id, AIRun.created_at == ref.created_at)
        if only_running:
            stmt = stmt.where(AIRun.status == AIRunStatus.RUNNING.value)
        result = await self.db.execute(
            stmt.values(**values).execution_options(synchronize_session=False)
        )
        return bool(getattr(result, "rowcount", 0))

    async def list_recent(self, *, task: str | None = None, limit: int = 50) -> Sequence[AIRun]:
        stmt = select(AIRun).order_by(AIRun.created_at.desc()).limit(limit)
        if task is not None:
            stmt = stmt.where(AIRun.task == task)
        return (await self.db.execute(stmt)).scalars().all()

    async def ensure_partitions(self, start: date, months: int) -> int:
        """Create monthly partitions of ai_runs and llm_calls (SECURITY DEFINER function)."""
        result = await self.db.execute(
            text("SELECT ensure_ai_log_partitions(:start, :months)"),
            {"start": start, "months": months},
        )
        return int(result.scalar_one())


class LLMCallRepository(BaseRepository[LLMCall]):
    model = LLMCall

    async def create(self, data: LLMCallCreate, tenant_id: uuid.UUID) -> LLMCall:
        values = data.model_dump()
        values["status"] = data.status.value
        values["purpose"] = data.purpose.value
        return await self.add(LLMCall(tenant_id=tenant_id, **values))

    async def list_for_run(self, run_id: uuid.UUID) -> Sequence[LLMCall]:
        stmt = (
            select(LLMCall)
            .where(LLMCall.ai_run_id == run_id)
            .order_by(LLMCall.created_at, LLMCall.attempt)
        )
        return (await self.db.execute(stmt)).scalars().all()


@dataclass(frozen=True)
class AIRunRepositories:
    runs: AIRunRepository
    calls: LLMCallRepository
    # The workspace's AI switches, for the router's backstop check (ADR 0080).
    features: AIFeatureSettingRepository | None = None


@asynccontextmanager
async def ai_run_repositories(
    ctx: TenantContext, factory: async_sessionmaker[AsyncSession] = SessionFactory
) -> AsyncIterator[AIRunRepositories]:
    """One tenant transaction with both repositories (commits on exit)."""
    async with tenant_session(ctx, factory) as session:
        yield AIRunRepositories(
            AIRunRepository(session),
            LLMCallRepository(session),
            AIFeatureSettingRepository(session),
        )

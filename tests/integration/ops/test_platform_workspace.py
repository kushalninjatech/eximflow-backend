"""The platform system workspace (#168 AC4): one row, never an organisation, and platform-level AI
runs recorded under it with RLS keeping them from every other workspace."""

from __future__ import annotations

from contextlib import AbstractAsyncContextManager
from decimal import Decimal

import pytest
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession, async_sessionmaker

from app.ai.prompts.registry import get_prompt_registry
from app.ai.readers.base import ReaderInput, UntrustedText
from app.ai.readers.intake import IntakeClassifyReader
from app.ai.router.budget import BudgetGuard
from app.ai.router.router import ModelRouter
from app.clients.budget.fake import MemoryBudgetStore
from app.clients.llm.fake import FakeLLMProvider
from app.core.constants import ActorType, AIRunStatus
from app.core.exceptions import NotFoundError
from app.core.platform_ops_constants import PLATFORM_TENANT_ID
from app.core.tenancy import TenantContext
from app.db.session import tenant_session
from app.repositories.ai_run import AIRunRepositories, ai_run_repositories
from app.services.ai_run_service import AIRunService
from app.services.platform_ops_service import PlatformOpsService
from tests.ai.conftest import VALID_INTENT, config
from tests.integration.conftest import Workspace


async def test_ac4_platform_workspace_exists_and_has_no_org(owner_engine: AsyncEngine) -> None:
    async with owner_engine.connect() as conn:
        rows = (
            await conn.execute(
                text(
                    "SELECT id, external_org_id, status, slug, home_cell FROM tenants "
                    "WHERE is_platform"
                )
            )
        ).all()
    assert rows == [(PLATFORM_TENANT_ID, None, "active", "eximflow-platform", "platform")]

    async with owner_engine.connect() as conn:
        with pytest.raises(IntegrityError, match="ck_tenants_platform_has_no_org"):
            async with conn.begin():
                await conn.execute(
                    text("UPDATE tenants SET external_org_id = 'org_staff_x' WHERE id = :id"),
                    {"id": PLATFORM_TENANT_ID},
                )
    # A second platform workspace is refused too.
    async with owner_engine.connect() as conn:
        with pytest.raises(IntegrityError, match="uq_tenants_platform"):
            async with conn.begin():
                await conn.execute(
                    text(
                        "INSERT INTO tenants (id, name, slug, status, home_cell, country, "
                        "base_currency, timezone, locale, fiscal_year_start_month, trade_roles, "
                        "signatories, is_platform) VALUES (gen_random_uuid(), 'x', "
                        "'second-platform', 'active', 'platform', 'IN', 'USD', 'UTC', 'en', 1, "
                        "ARRAY['exporter'], '[]'::jsonb, true)"
                    )
                )


def test_ac4_platform_context_is_the_system_in_the_platform_workspace() -> None:
    ctx = PlatformOpsService.platform_context(request_id="req-1")
    assert ctx == TenantContext(
        tenant_id=PLATFORM_TENANT_ID, actor_type=ActorType.SYSTEM, request_id="req-1"
    )


async def test_ac4_ai_run_recorded_under_platform_tenant(
    app_sessions: async_sessionmaker[AsyncSession], ws: Workspace
) -> None:
    def scope(ctx: TenantContext) -> AbstractAsyncContextManager[AIRunRepositories]:
        return ai_run_repositories(ctx, app_sessions)

    service = AIRunService(scope)
    fake = FakeLLMProvider(provider_name="anthropic")
    router = ModelRouter(
        config(),
        {"anthropic": fake},
        prompts=get_prompt_registry(),
        recorder=service,
        budget=BudgetGuard(
            MemoryBudgetStore(), daily_budget_usd=Decimal(10), requests_per_minute=100
        ),
    )
    fake.push("intake_classify", VALID_INTENT)
    platform = PlatformOpsService.platform_context()

    result = await IntakeClassifyReader(router).read(
        platform,
        ReaderInput(items=[UntrustedText("Synthetic notice text", "web", ref="reg-1")]),
        workflow="regwatch",
        node="relevance",
    )

    assert result.ok
    run = await service.get_run(platform, result.run.id)
    assert run.status is AIRunStatus.SUCCEEDED
    other = TenantContext(tenant_id=ws.tenant_id, actor_type=ActorType.SYSTEM)
    with pytest.raises(NotFoundError):
        await service.get_run(other, result.run.id)
    assert await service.list_calls(other, result.run.id) == []
    assert await service.list_calls(platform, result.run.id) != []
    # The row itself carries the platform tenant id, and RLS shows it only there.
    sql = text("SELECT tenant_id FROM ai_runs WHERE id = :id")
    async with tenant_session(platform, app_sessions) as s:
        assert (await s.execute(sql, {"id": result.run.id})).scalar_one() == PLATFORM_TENANT_ID
    async with tenant_session(other, app_sessions) as s:
        assert (await s.execute(sql, {"id": result.run.id})).all() == []

"""ai_runs / llm_calls on real Postgres: partitions, RLS isolation, service, router end to end."""

from __future__ import annotations

import uuid
from collections.abc import AsyncIterator
from contextlib import AbstractAsyncContextManager
from datetime import UTC, date, datetime
from decimal import Decimal

import pytest
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession, async_sessionmaker

from app.ai.prompts.registry import get_prompt_registry
from app.ai.readers.base import ReaderInput, UntrustedText
from app.ai.readers.message_intent import MessageIntentReader
from app.ai.router.budget import BudgetGuard
from app.ai.router.router import ModelRouter
from app.clients.budget.fake import MemoryBudgetStore
from app.clients.llm.fake import FakeLLMProvider
from app.core import clock
from app.core.constants import AIRunStatus, LLMCallPurpose, LLMCallStatus, ModelTier
from app.core.exceptions import NotFoundError
from app.core.ids import new_id
from app.core.tenancy import TenantContext
from app.db.session import tenant_session
from app.repositories.ai_run import AIRunRepositories, ai_run_repositories
from app.schemas.ai_run import AIRunCreate, AIRunFinish, AIRunRef, LLMCallCreate
from app.services.ai_run_service import AIRunService
from tests.ai.conftest import VALID_INTENT, config


@pytest.fixture
def service(app_sessions: async_sessionmaker[AsyncSession]) -> AIRunService:
    def scope(ctx: TenantContext) -> AbstractAsyncContextManager[AIRunRepositories]:
        return ai_run_repositories(ctx, app_sessions)

    return AIRunService(scope)


def run_create(created_at: datetime | None = None) -> AIRunCreate:
    return AIRunCreate(
        id=new_id(),
        created_at=created_at or clock.now(),
        workflow="intake",
        node="classify",
        task="message_intent",
        tier=ModelTier.DECIDE,
        prompt_id="message_intent",
        prompt_version="v1",
        prompt_hash="0" * 64,
        input_refs={"message": "m-1"},
        trace_id="f" * 32,
    )


def call_create(run: AIRunRef, attempt: int = 1) -> LLMCallCreate:
    return LLMCallCreate(
        ai_run_id=run.id,
        created_at=clock.now(),
        task="message_intent",
        attempt=attempt,
        purpose=LLMCallPurpose.PRIMARY,
        status=LLMCallStatus.OK,
        model="claude-haiku-5-5",
        provider="anthropic",
        prompt_id="message_intent",
        prompt_version="v1",
        input_tokens=120,
        output_tokens=30,
        cost_usd=Decimal("0.00002700"),
        latency_ms=420,
        provider_request_id="req_1",
        trace_id="f" * 32,
    )


async def _count(sessions: async_sessionmaker[AsyncSession], ctx: TenantContext, table: str) -> int:
    async with tenant_session(ctx, sessions) as s:
        return int((await s.execute(text(f"SELECT count(*) FROM {table}"))).scalar_one())


# ---------------------------------------------------------------- schema


async def test_tables_are_partitioned_by_month(owner_engine: AsyncEngine) -> None:
    async with owner_engine.connect() as conn:
        parents = set(
            (
                await conn.execute(
                    text(
                        "SELECT c.relname FROM pg_partitioned_table p JOIN pg_class c ON c.oid = p.partrelid"
                    )
                )
            ).scalars()
        )
        parts = set(
            (
                await conn.execute(
                    text(
                        "SELECT c.relname FROM pg_inherits i JOIN pg_class c ON c.oid = i.inhrelid "
                        "JOIN pg_class p ON p.oid = i.inhparent WHERE p.relname = 'ai_runs'"
                    )
                )
            ).scalars()
        )
        forced = (
            await conn.execute(
                text(
                    "SELECT bool_and(relrowsecurity AND relforcerowsecurity) FROM pg_class "
                    "WHERE relkind IN ('r', 'p') AND (relname LIKE 'ai_runs%' OR relname LIKE 'llm_calls%')"
                )
            )
        ).scalar_one()
    assert {"ai_runs", "llm_calls"} <= parents
    assert {"ai_runs_default", "ai_runs_p202611", "ai_runs_p202612", "ai_runs_p202801"} <= parts
    assert forced is True


async def test_app_role_cannot_read_a_partition_directly(
    app_sessions: async_sessionmaker[AsyncSession], tenant_a: TenantContext
) -> None:
    with pytest.raises(DBAPIError, match="permission denied"):
        async with tenant_session(tenant_a, app_sessions) as s:
            await s.execute(text("SELECT count(*) FROM ai_runs_p202612"))


async def test_app_role_can_add_future_partitions(
    service: AIRunService, tenant_a: TenantContext
) -> None:
    assert (
        await service.ensure_partitions(tenant_a, date(2028, 2, 1), 2) == 4
    )  # 2 months x 2 tables
    assert await service.ensure_partitions(tenant_a, date(2028, 2, 1), 2) == 0  # idempotent


async def test_partition_function_bounds_months(
    service: AIRunService, tenant_a: TenantContext
) -> None:
    with pytest.raises(DBAPIError, match="between 1 and 24"):
        await service.ensure_partitions(tenant_a, date(2028, 1, 1), 99)


# ---------------------------------------------------------------- service round trip


async def test_service_records_and_reads_a_run(
    service: AIRunService, tenant_a: TenantContext
) -> None:
    create = run_create()
    ref = await service.start_run(tenant_a, create)
    await service.record_call(tenant_a, call_create(ref, 1))
    await service.record_call(tenant_a, call_create(ref, 2))
    await service.finish_run(
        tenant_a,
        ref,
        AIRunFinish(
            status=AIRunStatus.SUCCEEDED,
            finished_at=clock.now(),
            model="claude-haiku-5-5",
            provider="anthropic",
            output={"intent": "rfq"},
            attempts=2,
            input_tokens=240,
            output_tokens=60,
            cost_usd=Decimal("0.00005400"),
            latency_ms=900,
        ),
    )

    run = await service.get_run(tenant_a, ref.id)
    calls = await service.list_calls(tenant_a, ref.id)

    assert run.status is AIRunStatus.SUCCEEDED
    assert run.output == {"intent": "rfq"}
    assert run.cost_usd == Decimal("0.00005400")
    assert run.input_refs == {"message": "m-1"}
    assert run.finished_at is not None
    assert [c.attempt for c in calls] == [1, 2]
    assert calls[0].cost_usd == Decimal("0.00002700")
    assert calls[0].status is LLMCallStatus.OK


async def test_rows_land_in_the_default_partition_outside_the_range(
    service: AIRunService, tenant_a: TenantContext
) -> None:
    ref = await service.start_run(tenant_a, run_create(datetime(2031, 5, 1, tzinfo=UTC)))
    run = await service.get_run(tenant_a, ref.id)
    assert run.id == ref.id


async def test_finishing_an_unknown_run_is_not_found(
    service: AIRunService, tenant_a: TenantContext
) -> None:
    ref = AIRunRef(id=uuid.uuid4(), created_at=clock.now())
    finish = AIRunFinish(status=AIRunStatus.FAILED, finished_at=clock.now())
    with pytest.raises(NotFoundError):
        await service.finish_run(tenant_a, ref, finish)
    with pytest.raises(NotFoundError):
        await service.get_run(tenant_a, ref.id)


# ---------------------------------------------------------------- RLS isolation


@pytest.mark.parametrize("table", ["ai_runs", "llm_calls"])
async def test_tenant_a_cannot_see_tenant_b_rows(
    table: str,
    service: AIRunService,
    app_sessions: async_sessionmaker[AsyncSession],
    tenant_a: TenantContext,
    tenant_b: TenantContext,
) -> None:
    ref = await service.start_run(tenant_b, run_create())
    await service.record_call(tenant_b, call_create(ref))

    assert await _count(app_sessions, tenant_a, table) == 0
    assert await _count(app_sessions, tenant_b, table) == 1
    with pytest.raises(NotFoundError):
        await service.get_run(tenant_a, ref.id)
    assert await service.list_calls(tenant_a, ref.id) == []


async def test_tenant_a_cannot_finish_tenant_b_run(
    service: AIRunService, tenant_a: TenantContext, tenant_b: TenantContext
) -> None:
    ref = await service.start_run(tenant_b, run_create())
    with pytest.raises(NotFoundError):
        await service.finish_run(
            tenant_a, ref, AIRunFinish(status=AIRunStatus.FAILED, finished_at=clock.now())
        )
    assert (await service.get_run(tenant_b, ref.id)).status is AIRunStatus.RUNNING


@pytest.mark.parametrize("table", ["ai_runs", "llm_calls"])
async def test_cannot_write_rows_for_another_tenant(
    table: str,
    app_sessions: async_sessionmaker[AsyncSession],
    tenant_a: TenantContext,
    tenant_b: TenantContext,
) -> None:
    with pytest.raises(DBAPIError, match="row-level security"):  # noqa: PT012 - needs the session
        async with ai_run_repositories(tenant_a, app_sessions) as repos:
            if table == "ai_runs":
                await repos.runs.create(run_create(), tenant_b.tenant_id)
            else:
                await repos.calls.create(
                    call_create(AIRunRef(id=new_id(), created_at=clock.now())), tenant_b.tenant_id
                )


@pytest.mark.parametrize("table", ["ai_runs", "llm_calls"])
async def test_no_tenant_context_sees_no_rows(
    table: str, owner_engine: AsyncEngine, service: AIRunService, tenant_a: TenantContext
) -> None:
    ref = await service.start_run(tenant_a, run_create())
    await service.record_call(tenant_a, call_create(ref))
    async with owner_engine.connect() as conn:
        assert (await conn.execute(text(f"SELECT count(*) FROM {table}"))).scalar_one() == 0


async def test_check_constraints_reject_unknown_status(
    app_sessions: async_sessionmaker[AsyncSession], tenant_a: TenantContext
) -> None:
    with pytest.raises(DBAPIError, match="ck_ai_runs_status"):
        async with tenant_session(tenant_a, app_sessions) as s:
            await s.execute(
                text(
                    "INSERT INTO ai_runs (id, created_at, tenant_id, workflow, node, task, tier, status,"
                    " prompt_id, prompt_version, prompt_hash, trace_id)"
                    " VALUES (:id, now(), :t, 'w', 'n', 'x', 'decide', 'bogus', 'p', 'v1', 'h', 't')"
                ),
                {"id": uuid.uuid4(), "t": tenant_a.tenant_id},
            )


# ---------------------------------------------------------------- router end to end


@pytest.fixture
async def recorded_router(
    service: AIRunService,
) -> AsyncIterator[tuple[ModelRouter, FakeLLMProvider]]:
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
    return router, fake


async def test_reader_run_is_persisted_with_every_call(
    recorded_router: tuple[ModelRouter, FakeLLMProvider],
    service: AIRunService,
    tenant_a: TenantContext,
    tenant_b: TenantContext,
) -> None:
    router, fake = recorded_router
    fake.push("message_intent", {"intent": "nonsense"}, VALID_INTENT)
    reader = MessageIntentReader(router)

    result = await reader.read(
        tenant_a,
        ReaderInput(items=[UntrustedText("Please quote 20 MT turmeric", "email", ref="msg-77")]),
        workflow="intake",
        node="intent",
    )

    assert result.ok
    run = await service.get_run(tenant_a, result.run.id)
    calls = await service.list_calls(tenant_a, result.run.id)
    assert run.status is AIRunStatus.SUCCEEDED
    assert result.output is not None
    assert run.output == result.output.model_dump(mode="json")
    assert run.prompt_hash == get_prompt_registry().get("message_intent", "v1").content_hash
    assert run.input_refs == {"item_0": "msg-77"}
    assert run.attempts == 2
    assert run.cost_usd == result.cost_usd
    assert [(c.purpose, c.status) for c in calls] == [
        (LLMCallPurpose.PRIMARY, LLMCallStatus.INVALID_OUTPUT),
        (LLMCallPurpose.VALIDATION_RETRY, LLMCallStatus.OK),
    ]
    assert all(c.trace_id == run.trace_id for c in calls)
    assert await service.list_calls(tenant_b, result.run.id) == []

"""AIRunService with in-memory repositories (DB behaviour is covered in tests/integration)."""

from __future__ import annotations

import uuid
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from datetime import date
from decimal import Decimal
from types import SimpleNamespace
from typing import Any, cast

import pytest

from app.core import clock
from app.core.constants import AIRunStatus, LLMCallPurpose, LLMCallStatus, ModelTier
from app.core.exceptions import NotFoundError
from app.core.ids import new_id
from app.core.tenancy import TenantContext
from app.repositories.ai_run import AIRunRepositories
from app.schemas.ai_run import AIRunCreate, AIRunFinish, AIRunRef, LLMCallCreate
from app.services.ai_run_service import AIRunService


class Runs:
    def __init__(self) -> None:
        self.rows: dict[uuid.UUID, dict[str, Any]] = {}

    async def create(self, data: AIRunCreate, tenant_id: uuid.UUID) -> None:
        self.rows[data.id] = {
            **data.model_dump(),
            "tenant_id": tenant_id,
            "status": AIRunStatus.RUNNING,
            "finished_at": None,
            "reason": None,
            "model": None,
            "provider": None,
            "output": None,
            "attempts": 0,
            "error": None,
        }

    async def finish(self, ref: AIRunRef, data: AIRunFinish) -> bool:
        if ref.id not in self.rows:
            return False
        self.rows[ref.id].update(data.model_dump())
        return True

    async def get_by_id(self, run_id: uuid.UUID) -> Any:
        row = self.rows.get(run_id)
        return SimpleNamespace(**row) if row else None

    async def ensure_partitions(self, start: date, months: int) -> int:
        return months * 2


class Calls:
    def __init__(self) -> None:
        self.rows: list[dict[str, Any]] = []

    async def create(self, data: LLMCallCreate, tenant_id: uuid.UUID) -> None:
        self.rows.append({**data.model_dump(), "id": new_id(), "tenant_id": tenant_id})

    async def list_for_run(self, run_id: uuid.UUID) -> list[Any]:
        return [SimpleNamespace(**r) for r in self.rows if r["ai_run_id"] == run_id]


@pytest.fixture
def stores() -> tuple[Runs, Calls]:
    return Runs(), Calls()


@pytest.fixture
def service(stores: tuple[Runs, Calls]) -> AIRunService:
    runs, calls = stores

    @asynccontextmanager
    async def scope(ctx: TenantContext) -> AsyncIterator[AIRunRepositories]:
        yield cast(AIRunRepositories, SimpleNamespace(runs=runs, calls=calls))

    return AIRunService(scope)


def create() -> AIRunCreate:
    return AIRunCreate(
        id=new_id(),
        created_at=clock.now(),
        workflow="w",
        node="n",
        task="intake_classify",
        tier=ModelTier.DECIDE,
        prompt_id="intake_classify",
        prompt_version="v1",
        prompt_hash="h",
        trace_id="t",
    )


async def test_round_trip_returns_schemas(
    service: AIRunService, stores: tuple[Runs, Calls], tenant_a: TenantContext
) -> None:
    ref = await service.start_run(tenant_a, create())
    await service.record_call(
        tenant_a,
        LLMCallCreate(
            ai_run_id=ref.id,
            created_at=clock.now(),
            task="intake_classify",
            attempt=1,
            purpose=LLMCallPurpose.PRIMARY,
            status=LLMCallStatus.OK,
            model="m",
            provider="p",
            prompt_id="intake_classify",
            prompt_version="v1",
            cost_usd=Decimal("0.0001"),
            trace_id="t",
        ),
    )
    await service.finish_run(
        tenant_a,
        ref,
        AIRunFinish(status=AIRunStatus.SUCCEEDED, finished_at=clock.now(), attempts=1),
    )

    run = await service.get_run(tenant_a, ref.id)
    calls = await service.list_calls(tenant_a, ref.id)

    assert run.status is AIRunStatus.SUCCEEDED
    assert run.attempts == 1
    assert [c.cost_usd for c in calls] == [Decimal("0.0001")]
    assert stores[0].rows[ref.id]["tenant_id"] == tenant_a.tenant_id


async def test_missing_runs_raise_not_found(service: AIRunService, tenant_a: TenantContext) -> None:
    with pytest.raises(NotFoundError):
        await service.get_run(tenant_a, uuid.uuid4())
    with pytest.raises(NotFoundError):
        await service.finish_run(
            tenant_a,
            AIRunRef(id=uuid.uuid4(), created_at=clock.now()),
            AIRunFinish(status=AIRunStatus.FAILED, finished_at=clock.now()),
        )


async def test_ensure_partitions_delegates(service: AIRunService, tenant_a: TenantContext) -> None:
    assert await service.ensure_partitions(tenant_a, date(2027, 1, 1)) == 6

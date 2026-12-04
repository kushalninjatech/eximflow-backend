"""Router extensions on real Postgres (ADR 0013 amendment, AG1.5): batch results become `ai_runs`
rows with mode `batch` and batch costs, exactly once; transcribe runs are recorded with their
speech tier and per-minute cost; with the workspace's switch off nothing is written or called."""

from __future__ import annotations

from contextlib import AbstractAsyncContextManager
from decimal import Decimal
from pathlib import Path

import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.ai.router.batch import AudioInput, BatchInput
from app.ai.router.router import RunContext
from app.ai.schemas.intake import IntakeClassification
from app.clients.llm.base import LLMMessage, LLMUsage
from app.clients.llm.fake import FakeReply
from app.clients.speech.fake import FakeTranscript
from app.core import clock
from app.core.ai_features import AIFeature
from app.core.constants import SPEECH_TIER, ActorType, AIRunStatus, LLMCallStatus, RunMode
from app.core.exceptions import AIFeatureDisabledError
from app.core.tenancy import TenantContext
from app.db.session import tenant_session
from app.repositories.ai_run import AIRunRepositories, ai_run_repositories
from app.schemas.ai_run import AIRunFinish, AIRunRef
from app.services.ai_run_service import AIRunService
from tests.ai.conftest import VALID_INTENT
from tests.ai.router_ext_support import ExtHarness, make_ext
from tests.ai_switches import turn_off
from tests.integration.conftest import Workspace

USAGE = LLMUsage(input_tokens=1000, cached_input_tokens=400, output_tokens=200)
BATCH_COST = Decimal("0.00102000")  # half of a-1's 0.00204 for USAGE
META = RunContext(workflow="shadow", node="judge")


@pytest.fixture
def service(app_sessions: async_sessionmaker[AsyncSession]) -> AIRunService:
    def scope(ctx: TenantContext) -> AbstractAsyncContextManager[AIRunRepositories]:
        return ai_run_repositories(ctx, app_sessions)

    return AIRunService(scope)


@pytest.fixture
def harness(tmp_path: Path, service: AIRunService) -> ExtHarness:
    return make_ext(tmp_path, features=service, recorder=service)


def ctx_of(ws: Workspace) -> TenantContext:
    return TenantContext(tenant_id=ws.tenant_id, actor_type=ActorType.SYSTEM)


async def count(sessions: async_sessionmaker[AsyncSession], ctx: TenantContext, sql: str) -> int:
    async with tenant_session(ctx, sessions) as s:
        return int((await s.execute(text(sql))).scalar_one())


def batch_items(n: int) -> list[BatchInput]:
    return [
        BatchInput(f"k{i}", [LLMMessage.user(f"quote {i}")], input_refs={"message": f"m-{i}"})
        for i in range(n)
    ]


async def test_batch_results_become_ai_runs_rows_with_mode_batch_and_batch_costs(
    harness: ExtHarness,
    service: AIRunService,
    app_sessions: async_sessionmaker[AsyncSession],
    ws: Workspace,
) -> None:
    ctx = ctx_of(ws)
    harness.a.push("intent_batch", *(FakeReply(output=VALID_INTENT, usage=USAGE),) * 2)
    ticket = await harness.router.submit_batch(
        ctx, "intent_batch", items=batch_items(2), output_type=IntakeClassification, meta=META
    )
    for item in ticket.items:
        run = await service.get_run(ctx, item.run_id)
        assert run.status is AIRunStatus.RUNNING
        assert run.mode is RunMode.BATCH
        assert run.input_refs["batch_ref"] == str(ticket.batch_ref)

    collection = await harness.router.collect_batch(ctx, ticket, output_type=IntakeClassification)
    assert collection.done

    for item in ticket.items:
        run = await service.get_run(ctx, item.run_id)
        calls = await service.list_calls(ctx, item.run_id)
        assert run.status is AIRunStatus.SUCCEEDED
        assert run.mode is RunMode.BATCH
        assert run.cost_usd == BATCH_COST
        assert (run.input_tokens, run.cached_input_tokens, run.output_tokens) == (1000, 400, 200)
        assert run.output is not None
        assert run.output["intent"] == "rfq"
        assert [(c.status, c.cost_usd) for c in calls] == [(LLMCallStatus.OK, BATCH_COST)]
        assert calls[0].provider_request_id is not None
        assert calls[0].provider_request_id.startswith(f"{ticket.batch_id}/")

    # A second collector (a redelivered task) finds the runs finished and writes nothing.
    await harness.router.collect_batch(ctx, ticket, output_type=IntakeClassification)
    assert await count(app_sessions, ctx, "SELECT count(*) FROM llm_calls") == 2
    assert await count(app_sessions, ctx, "SELECT count(*) FROM ai_runs") == 2


async def test_finish_if_running_claims_a_run_once_and_only_in_its_tenant(
    service: AIRunService, harness: ExtHarness, ws: Workspace, other_ws: Workspace
) -> None:
    ctx, other = ctx_of(ws), ctx_of(other_ws)
    harness.a.push("intent_batch", FakeReply(output=VALID_INTENT, usage=USAGE))
    ticket = await harness.router.submit_batch(
        ctx, "intent_batch", items=batch_items(1), output_type=IntakeClassification, meta=META
    )
    item = ticket.items[0]
    ref = AIRunRef(id=item.run_id, created_at=item.run_created_at)
    finish = AIRunFinish(status=AIRunStatus.DEFERRED, finished_at=clock.now(), reason="x")
    assert not await service.finish_run_if_running(other, ref, finish)  # RLS: not visible
    assert await service.finish_run_if_running(ctx, ref, finish)
    assert not await service.finish_run_if_running(ctx, ref, finish)
    assert (await service.get_run(ctx, item.run_id)).status is AIRunStatus.DEFERRED


async def test_transcribe_run_is_recorded_with_speech_tier_and_minute_cost(
    harness: ExtHarness, service: AIRunService, ws: Workspace
) -> None:
    ctx = ctx_of(ws)
    harness.speech["speechco"].push("note_transcribe", FakeTranscript("note", Decimal("90")))
    audio = AudioInput(b"OggS-synthetic", "audio/ogg", Decimal("90"))
    result = await harness.router.transcribe(ctx, "note_transcribe", audio=audio, meta=META)
    assert result.ok
    run = await service.get_run(ctx, result.run.id)
    assert run.tier == SPEECH_TIER
    assert run.mode is RunMode.TRANSCRIBE
    assert run.cost_usd == Decimal("0.00900000")  # 1.5 min x $0.006
    assert run.output == {"language": "en", "duration_s": "90", "segments": 1, "characters": 4}
    assert "audio_sha256" in run.input_refs


async def test_ai_off_batch_and_transcribe_write_no_rows_and_call_nothing(
    harness: ExtHarness, app_sessions: async_sessionmaker[AsyncSession], ws: Workspace
) -> None:
    ctx = ctx_of(ws)
    await turn_off(ws.sessions, ws.tenant_id, AIFeature.SMART_INBOX)
    harness.a.push("intent_batch", FakeReply(output=VALID_INTENT, usage=USAGE))
    with pytest.raises(AIFeatureDisabledError):
        await harness.router.submit_batch(
            ctx, "intent_batch", items=batch_items(2), output_type=IntakeClassification, meta=META
        )
    audio = AudioInput(b"OggS-synthetic", "audio/ogg", Decimal("5"))
    with pytest.raises(AIFeatureDisabledError):
        await harness.router.transcribe(ctx, "note_transcribe", audio=audio, meta=META)
    assert harness.provider_calls() == 0
    assert harness.a.batches == {}
    assert await count(app_sessions, ctx, "SELECT count(*) FROM ai_runs") == 0
    assert await count(app_sessions, ctx, "SELECT count(*) FROM llm_calls") == 0

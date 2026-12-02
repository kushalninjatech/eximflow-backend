"""The `messages_analysed` meter on the Smart inbox (ADR 0214): one per card, never for a deferred
run or a redelivered task; a used-up `pause` allowance (or AI off) leaves the message stored and
unanalysed, with no usage."""

from __future__ import annotations

from app.ai.readers.intake import IntakeClassifyReader, TranslationReader
from app.clients.llm.base import ProviderUnavailableError
from app.core.ai_features import AIFeature
from app.core.ai_usage import AllowanceBehaviour, Meter
from app.core.intake_constants import AnalysisStatus
from app.services.ai_feature_service import AIFeatureGate
from app.services.intake_graph import IntakeGraph
from tests.ai_switches import turn_off
from tests.intake_fixtures import classification, intake_harness
from tests.integration.ai_usage.support import events, set_allowance, used
from tests.integration.conftest import Workspace
from tests.integration.intake.support import Env, make_env

QUERY = "Hello, could you share the status of container CSQU3054383? We need the ETA."
MESSAGES = Meter.MESSAGES_ANALYSED


def gated(env: Env) -> IntakeGraph:
    """The graph as the worker builds it: with the workspace's AI switches."""
    return IntakeGraph(
        env.ws.sessions,
        storage=env.storage,
        translator=TranslationReader(env.harness.router),
        classifier=IntakeClassifyReader(env.harness.router),
        documents=env.documents,
        features=AIFeatureGate.on(env.ws.sessions),
    )


def calls(env: Env) -> int:
    return sum(len(f.calls) for f in (env.harness.a, env.harness.o, env.harness.g))


async def test_an_analysed_message_counts_once_however_often_the_task_runs(
    ws: Workspace,
) -> None:
    env = await make_env(ws)
    env.harness.a.push("intake_classify", classification(evidence=[]))
    stored = await env.ingest(QUERY)
    assert stored.message_id is not None
    first = await gated(env).run(env.ctx, stored.message_id)
    assert first.status is AnalysisStatus.COMPLETED
    again = await gated(env).run(env.ctx, stored.message_id)
    assert again.skipped
    [event] = await events(ws, MESSAGES)
    assert event.quantity == 1
    assert event.subject_type == "message_thread"
    assert event.feature == "smart_inbox"
    assert event.idempotency_key == f"messages_analysed:message:{stored.message_id}"
    assert event.ai_run_ids  # the classification run


async def test_a_deferred_analysis_is_free_and_its_retry_counts(ws: Workspace) -> None:
    env = await make_env(ws, intake_harness(providers=("anthropic",)))
    env.harness.a.push("intake_classify", ProviderUnavailableError("anthropic", "a-1", "down"))
    stored = await env.ingest(QUERY)
    assert stored.message_id is not None
    first = await gated(env).run(env.ctx, stored.message_id)
    assert first.status is AnalysisStatus.DEFERRED
    assert await events(ws, MESSAGES) == []
    env.harness.a.push("intake_classify", classification(evidence=[]))
    assert (await gated(env).run(env.ctx, stored.message_id)).status is AnalysisStatus.COMPLETED
    assert await used(ws, MESSAGES) == 1


async def test_a_card_that_needs_review_still_counts(ws: Workspace) -> None:
    env = await make_env(ws)
    for fake in (env.harness.a, env.harness.o, env.harness.g):
        fake.push("intake_classify", "not json", "still not json")
    outcome = await env.run("Please find our purchase order PO No. PO-4471 attached.")
    assert outcome.status is AnalysisStatus.NEEDS_REVIEW
    assert await used(ws, MESSAGES) == 1


async def test_a_used_up_pause_allowance_leaves_messages_unanalysed(ws: Workspace) -> None:
    env = await make_env(ws)
    await set_allowance(ws, MESSAGES, 1, AllowanceBehaviour.PAUSE)
    env.harness.a.push("intake_classify", classification(evidence=[]))
    first = await env.ingest(QUERY)
    assert first.message_id is not None
    assert (await gated(env).run(env.ctx, first.message_id)).status is AnalysisStatus.COMPLETED
    before = calls(env)

    second = await env.ingest("Any news on the BL draft for EXP-0418?")
    assert second.message_id is not None
    outcome = await gated(env).run(env.ctx, second.message_id)
    assert outcome.skipped
    assert calls(env) == before
    assert await used(ws, MESSAGES) == 1
    gate = AIFeatureGate.on(ws.sessions)
    decision = await gate.decision(env.ctx, AIFeature.SMART_INBOX)
    assert decision.reason.value == "allowance_exhausted"
    # Other AI features carry on.
    assert await gate.enabled(env.ctx, AIFeature.DOCUMENT_READING)


async def test_ai_off_records_no_usage(ws: Workspace) -> None:
    env = await make_env(ws)
    await turn_off(ws.sessions, ws.tenant_id, AIFeature.SMART_INBOX)
    stored = await env.ingest(QUERY)
    assert stored.message_id is not None
    assert (await gated(env).run(env.ctx, stored.message_id)).skipped
    assert await events(ws) == []
    assert calls(env) == 0

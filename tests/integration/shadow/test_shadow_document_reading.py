"""Document reading in shadow mode (ADR 0212), end to end on the real database.

A BL draft is read in shadow: models are called (through the router's real switch backstop), but
no `document_fields` row, no evidence, no approval and no outbox item is written, and the reading
is invisible on the document. A person then types the fields; the comparator writes per-field
matches and `/ai/accuracy` shows n with its interval.
"""

from __future__ import annotations

import uuid
from collections.abc import Mapping
from contextlib import AbstractAsyncContextManager
from datetime import timedelta
from decimal import Decimal
from typing import Any

import httpx
import pytest
from sqlalchemy import select

from app.ai.prompts.registry import get_prompt_registry
from app.ai.router.budget import BudgetGuard
from app.ai.router.config import get_router_config
from app.ai.router.router import ModelRouter
from app.clients.budget.fake import MemoryBudgetStore
from app.clients.llm.base import LLMProvider
from app.clients.queue.fake import FakeTaskQueue
from app.clients.storage.base import ObjectStorage
from app.core import clock
from app.core.extraction_constants import ExtractionStatus
from app.core.shadow import ShadowJob
from app.core.tenancy import TenantContext
from app.db.session import tenant_session
from app.models.ai_run import AIRun
from app.models.ai_usage import AIUsageEvent
from app.models.audit import AuditLog, DomainEvent
from app.repositories.ai_run import AIRunRepositories, ai_run_repositories
from app.repositories.extraction import workflow_scope
from app.services.ai_run_service import AIRunService
from app.services.extraction_service import ExtractionRunner, readers_for
from app.workers import extraction as extraction_worker
from app.workers.extraction import queue_after_render
from evals.suites.extraction.runner import ScriptedProviders
from evals.synth.generate import generate_shipment
from tests.integration.conftest import Workspace
from tests.integration.extraction.conftest import ai_ctx, queued_runs, render, upload
from tests.integration.shadow.support import (
    accuracy_of,
    compare_and_rollup,
    effects,
    gate_for,
    matches,
    runs,
    set_mode,
    sys_ctx,
)

SYNTH = generate_shipment(52, industry="chemicals", with_lc=False, degrade_share=0)


def gated_runner(
    ws: Workspace,
    storage: ObjectStorage,
    queue: FakeTaskQueue,
    providers: Mapping[str, LLMProvider],
) -> ExtractionRunner:
    """The extraction runner with a router that checks the workspace's real switches."""

    def scope(ctx: TenantContext) -> AbstractAsyncContextManager[AIRunRepositories]:
        return ai_run_repositories(ctx, ws.sessions)

    router = ModelRouter(
        get_router_config(),
        providers,
        prompts=get_prompt_registry(),
        recorder=AIRunService(scope),
        budget=BudgetGuard(
            MemoryBudgetStore(), daily_budget_usd=Decimal("100"), requests_per_minute=100_000
        ),
        features=gate_for(ws),
    )
    return ExtractionRunner(
        workflow_scope(ws.sessions), storage, queue, readers_for(router), ocr=None
    )


def model_calls(scripted: ScriptedProviders) -> int:
    return sum(len(p.calls) for p in scripted.providers.values())  # type: ignore[attr-defined]


async def read_in_shadow(
    client: httpx.AsyncClient,
    ws: Workspace,
    storage: ObjectStorage,
    queue: FakeTaskQueue,
    scripted: ScriptedProviders,
    monkeypatch: pytest.MonkeyPatch,
) -> str:
    doc = await upload(client, ws, SYNTH.files["BL_DRAFT"].pdf, type_code="BL_DRAFT")
    doc_id = str(doc["id"])
    assert await render(ws, storage, doc_id) == "rendered"
    run_id = await queue_after_render(ai_ctx(ws), uuid.UUID(doc_id), ws.sessions, queue)
    assert run_id is not None
    assert queued_runs(queue) == [run_id]
    scripted.current = SYNTH.files["BL_DRAFT"]
    monkeypatch.setattr(extraction_worker, "session_factory", lambda: ws.sessions)
    monkeypatch.setattr(
        extraction_worker,
        "build_runner",
        lambda sessions: gated_runner(ws, storage, queue, scripted.providers),
    )
    status = await extraction_worker.run_extraction(ai_ctx(ws), run_id)
    assert status is ExtractionStatus.SUCCEEDED
    return doc_id


async def test_bl_draft_read_in_shadow_writes_nothing_and_is_compared_with_the_person(
    client: httpx.AsyncClient,
    ws: Workspace,
    storage: ObjectStorage,
    queue: FakeTaskQueue,
    scripted: ScriptedProviders,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    await set_mode(client, ws, "document_reading", "shadow")
    before = await effects(ws)
    doc_id = await read_in_shadow(client, ws, storage, queue, scripted, monkeypatch)

    # Models were called, through the router's real backstop, and recorded.
    assert model_calls(scripted) > 0
    async with tenant_session(sys_ctx(ws), ws.sessions) as s:
        assert (await s.execute(select(AIRun))).scalars().first() is not None
        events = set((await s.execute(select(DomainEvent.type))).scalars())
        audit = [
            a.summary
            for a in (
                await s.execute(select(AuditLog).where(AuditLog.subject_id == uuid.UUID(doc_id)))
            ).scalars()
        ]
    # Nothing reached the document, Approvals or the outbox, and nothing was metered
    # (shadow is never billable, ADR 0210 §9).
    assert await effects(ws) == before
    async with tenant_session(sys_ctx(ws), ws.sessions) as s:
        assert (await s.execute(select(AIUsageEvent))).scalars().first() is None
    assert "document.extraction_finished" not in events
    assert "document.fields_extracted" not in events
    assert not [a for a in audit if "AI" in a or "read" in a.lower()]
    shown = await client.get(f"/api/v1/documents/{doc_id}/extraction", headers=ws.headers())
    assert shown.status_code == 404
    fields = (await client.get(f"/api/v1/documents/{doc_id}/fields", headers=ws.headers())).json()
    assert all(f["value"] is None for g in fields["groups"] for f in g["fields"])
    refused = await client.post(f"/api/v1/documents/{doc_id}/extract", headers=ws.headers())
    assert refused.status_code == 409
    assert refused.json()["details"]["reason"] == "shadow_for_workspace"

    # What it would have written is one shadow run, with provenance.
    [run] = await runs(ws, ShadowJob.DOCUMENT_READING)
    assert run.subject_id == uuid.UUID(doc_id)
    assert run.model is not None
    assert run.ai_run_ids
    read: dict[str, Any] = {f["key"]: f for f in run.output["fields"] if f["row"] is None}
    assert run.output["document_type"] == "BL_DRAFT"
    assert len(read) >= 2

    # A person types two fields: one as the AI read it, one differently.
    same, other = sorted(read)[:2]
    for key, value in ((same, read[same]["value"]), (other, "Typed differently 123")):
        r = await client.patch(
            f"/api/v1/documents/{doc_id}/fields/{key}",
            json={"value": value, "reason": "Typed from the paper copy"},
            headers=ws.headers(),
        )
        assert r.status_code == 200, r.text

    report = await compare_and_rollup(ws, clock.now() + timedelta(days=3))
    assert report.compared == 1
    [match] = await matches(ws, ShadowJob.DOCUMENT_READING)
    assert match.verdict == "partial"
    assert match.field_scores == {same: 1.0, other: 0.0}
    assert (match.fields_scored, match.fields_matched) == (2, 1)
    assert match.human_action_at is not None

    row = await accuracy_of(client, ws, ShadowJob.DOCUMENT_READING)
    assert row["mode"] == "shadow"
    assert (row["runs"], row["compared"], row["pending"]) == (1, 1, 0)
    assert row["verdicts"]["partial"] == 1
    assert row["match_rate"] == {
        "value": 0.0,
        "n": 1,
        "successes": 0,
        "lower": 0.0,
        "upper": pytest.approx(0.793451, abs=1e-6),
    }
    fa = row["field_accuracy"]
    assert (fa["n"], fa["successes"], fa["value"]) == (2, 1, 0.5)
    assert 0 < fa["lower"] < 0.5 < fa["upper"] < 1

    samples = await client.get("/api/v1/ai/accuracy/document_reading/samples", headers=ws.headers())
    assert samples.status_code == 200, samples.text
    [sample] = samples.json()["items"]
    assert sample["status"] == "compared"
    assert sample["match"]["verdict"] == "partial"
    assert sample["match"]["verdict_label"] == "Partly the same"


async def test_a_redelivered_shadow_reading_records_once(
    client: httpx.AsyncClient,
    ws: Workspace,
    storage: ObjectStorage,
    queue: FakeTaskQueue,
    scripted: ScriptedProviders,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    await set_mode(client, ws, "document_reading", "shadow")
    await read_in_shadow(client, ws, storage, queue, scripted, monkeypatch)
    [run_id] = queued_runs(queue)
    calls = model_calls(scripted)
    again = await extraction_worker.run_extraction(ai_ctx(ws), run_id)
    assert again is ExtractionStatus.SKIPPED  # finished: a redelivery is a no-op
    assert model_calls(scripted) == calls
    assert len(await runs(ws, ShadowJob.DOCUMENT_READING)) == 1


async def test_a_normal_reading_queued_before_shadow_is_closed_unread(
    client: httpx.AsyncClient,
    ws: Workspace,
    storage: ObjectStorage,
    queue: FakeTaskQueue,
    scripted: ScriptedProviders,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    doc = await upload(client, ws, SYNTH.files["CI"].pdf, type_code="CI")
    assert await render(ws, storage, str(doc["id"])) == "rendered"
    r = await client.post(f"/api/v1/documents/{doc['id']}/extract", headers=ws.headers())
    assert r.status_code == 202, r.text
    await set_mode(client, ws, "document_reading", "shadow")
    monkeypatch.setattr(extraction_worker, "session_factory", lambda: ws.sessions)
    monkeypatch.setattr(
        extraction_worker,
        "build_runner",
        lambda sessions: gated_runner(ws, storage, queue, scripted.providers),
    )
    status = await extraction_worker.run_extraction(ai_ctx(ws), uuid.UUID(r.json()["id"]))
    assert status is ExtractionStatus.SKIPPED
    run = (
        await client.get(f"/api/v1/documents/{doc['id']}/extraction", headers=ws.headers())
    ).json()
    assert (run["status"], run["reason"]) == ("skipped", "ai_feature_shadow")
    assert model_calls(scripted) == 0
    assert await runs(ws) == []


async def test_bank_details_read_in_shadow_are_stored_encrypted_and_masked(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    """A sensitive field's value never sits in plaintext in a shadow run (ADR 0067)."""
    from app.core.document_constants import EvidenceSource
    from app.repositories.document import DocumentRepositories
    from app.repositories.shadow import ShadowRunRepository
    from app.schemas.document import ExtractedEvidenceIn, ExtractedFieldIn
    from app.services.document_field_service import DocumentFieldService
    from app.services.shadow.compare import run_view
    from app.services.shadow.sink import DbShadowSink

    doc = await upload(client, ws, SYNTH.files["CI"].pdf, type_code="CI")
    account = "DE44500105175407324931"
    item = ExtractedFieldIn(
        field_key="payment.beneficiary_account",
        value=account,
        confidence=Decimal("0.97"),
        model="fake-model",
        prompt_version="v1",
        ai_run_id=uuid.uuid4(),
        evidence=[ExtractedEvidenceIn(page_number=1, quote=account, source=EvidenceSource.TEXT)],
    )
    async with tenant_session(sys_ctx(ws), ws.sessions) as s:
        service = DocumentFieldService(sys_ctx(ws), DocumentRepositories.for_session(s))
        sink = DbShadowSink(sys_ctx(ws), ShadowRunRepository(s))
        result = await service.write_extracted(uuid.UUID(str(doc["id"])), [item], shadow=sink)
    assert result.written == 0
    [run] = await runs(ws, ShadowJob.DOCUMENT_READING)
    [stored] = run.output["fields"]
    assert stored["sensitive"] is True
    assert account not in str(run.output)
    assert str(stored["value"]).startswith("enc:v1:")
    assert run_view(sys_ctx(ws), run).output["fields"][0]["value"] == account
    page = await client.get("/api/v1/ai/accuracy/document_reading/samples", headers=ws.headers())
    assert account not in page.text
    assert page.json()["items"][0]["output"]["fields"][0]["value"] == "••••"

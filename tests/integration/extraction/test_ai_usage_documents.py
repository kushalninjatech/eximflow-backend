"""AI-on and AI-off acceptance of AG1.4 for Document reading (ADR 0214, plan §9 AG1.4):

- a 3-page document read twice (task redelivered) records exactly 3 pages;
- with the allowance used up and behaviour `pause`, `POST /documents/{id}/extract` answers 409
  with reason `allowance_exhausted` and a queued reading closes `skipped`;
- with `continue`, overage is recorded;
- with AI off: no usage events, manual field entry works and `/ai/usage` reads zero.
"""

from __future__ import annotations

import io
import uuid
from collections.abc import Mapping
from contextlib import AbstractAsyncContextManager
from decimal import Decimal
from typing import Any

import httpx
import pypdfium2 as pdfium
import pytest
from sqlalchemy import text

from app.ai.prompts.registry import get_prompt_registry
from app.ai.router.budget import BudgetGuard
from app.ai.router.config import get_router_config
from app.ai.router.router import ModelRouter
from app.clients.budget.fake import MemoryBudgetStore
from app.clients.llm.base import LLMProvider
from app.clients.queue.fake import FakeTaskQueue
from app.clients.storage.base import ObjectStorage
from app.core.ai_usage import AllowanceBehaviour, Meter
from app.core.extraction_constants import ExtractionStatus
from app.core.tenancy import TenantContext
from app.db.session import tenant_session
from app.repositories.ai_run import AIRunRepositories, ai_run_repositories
from app.repositories.extraction import workflow_scope
from app.services.ai_run_service import AIRunService
from app.services.extraction_service import ExtractionRunner, readers_for
from app.workers import extraction as extraction_worker
from app.workers.extraction import queue_after_render
from evals.suites.extraction.runner import ScriptedProviders
from evals.synth.generate import generate_shipment
from tests.integration.ai_usage.support import events, monthly, set_allowance, sql, used
from tests.integration.conftest import Workspace
from tests.integration.extraction.conftest import ai_ctx, render, runner_for, upload

SYNTH = generate_shipment(41, industry="chemicals", with_lc=False, degrade_share=0)
PAGES = Meter.DOCUMENT_PAGES_READ


def three_pages(pdf: bytes) -> bytes:
    """The synthetic invoice's page three times: a 3-page document."""
    src = pdfium.PdfDocument(pdf)
    out = pdfium.PdfDocument.new()
    for _ in range(3):
        out.import_pages(src, [0])
    buf = io.BytesIO()
    out.save(buf)
    return buf.getvalue()


THREE = three_pages(SYNTH.files["CI"].pdf)


def model_calls(scripted: ScriptedProviders) -> int:
    return sum(len(p.calls) for p in scripted.providers.values())  # type: ignore[attr-defined]


def unique(pdf: bytes) -> bytes:
    """Distinct bytes per upload (uploads are de-duplicated by SHA-256): a trailing comment."""
    return pdf + f"% {uuid.uuid4().hex}\n".encode()


async def rendered(client: httpx.AsyncClient, ws: Workspace, storage: ObjectStorage) -> str:
    doc = await upload(
        client, ws, unique(THREE), type_code="CI", filename=f"ci-{uuid.uuid4().hex[:6]}.pdf"
    )
    assert await render(ws, storage, str(doc["id"])) == "rendered"
    return str(doc["id"])


async def queue_reading(client: httpx.AsyncClient, ws: Workspace, doc_id: str) -> uuid.UUID:
    r = await client.post(f"/api/v1/documents/{doc_id}/extract", headers=ws.headers())
    assert r.status_code == 202, r.text
    return uuid.UUID(r.json()["id"])


@pytest.fixture
def worker(
    monkeypatch: pytest.MonkeyPatch,
    ws: Workspace,
    storage: ObjectStorage,
    queue: FakeTaskQueue,
    scripted: ScriptedProviders,
) -> None:
    """`eximflow.extraction.run` on the test database with the scripted providers."""
    scripted.current = SYNTH.files["CI"]
    monkeypatch.setattr(extraction_worker, "session_factory", lambda: ws.sessions)
    monkeypatch.setattr(
        extraction_worker,
        "build_runner",
        lambda sessions: runner_for(ws, storage, queue, scripted.providers),
    )


def gated_runner(
    ws: Workspace,
    storage: ObjectStorage,
    queue: FakeTaskQueue,
    providers: Mapping[str, LLMProvider],
) -> ExtractionRunner:
    """The runner on a router with its AI-switch backstop (`AIRunService` as `FeatureGate`)."""

    def scope(ctx: TenantContext) -> AbstractAsyncContextManager[AIRunRepositories]:
        return ai_run_repositories(ctx, ws.sessions)

    recorder = AIRunService(scope)
    router = ModelRouter(
        get_router_config(),
        providers,
        prompts=get_prompt_registry(),
        recorder=recorder,
        budget=BudgetGuard(
            MemoryBudgetStore(), daily_budget_usd=Decimal("100"), requests_per_minute=100_000
        ),
        features=recorder,
    )
    return ExtractionRunner(
        workflow_scope(ws.sessions), storage, queue, readers_for(router), ocr=None
    )


async def run_status(client: httpx.AsyncClient, ws: Workspace, doc_id: str) -> dict[str, Any]:
    r = await client.get(f"/api/v1/documents/{doc_id}/extraction", headers=ws.headers())
    assert r.status_code == 200, r.text
    return dict(r.json())


# ---------------------------------------------------------------- AI on


@pytest.mark.usefixtures("worker")
async def test_a_three_page_document_read_twice_counts_three_pages(
    client: httpx.AsyncClient,
    ws: Workspace,
    storage: ObjectStorage,
    queue: FakeTaskQueue,
    scripted: ScriptedProviders,
) -> None:
    doc_id = await rendered(client, ws, storage)
    run_id = await queue_reading(client, ws, doc_id)
    status = await extraction_worker.run_extraction(ai_ctx(ws), run_id)
    assert status in (ExtractionStatus.SUCCEEDED, ExtractionStatus.NEEDS_REVIEW)
    assert await used(ws, PAGES) == 3

    # The task is redelivered after it finished: nothing is claimed, nothing counted.
    assert await extraction_worker.run_extraction(ai_ctx(ws), run_id) is ExtractionStatus.SKIPPED
    # A second worker resumed the same run from its checkpoint (the broker redelivered the task
    # while the first was finishing): it finishes again, and the pages still count once.
    async with tenant_session(ai_ctx(ws), ws.sessions) as s:
        await s.execute(
            text("UPDATE extraction_runs SET status = 'running' WHERE id = :id"), {"id": run_id}
        )
    assert await runner_for(ws, storage, queue, scripted.providers).run(ai_ctx(ws), run_id) in (
        ExtractionStatus.SUCCEEDED,
        ExtractionStatus.NEEDS_REVIEW,
    )
    assert await used(ws, PAGES) == 3
    [event] = await events(ws, PAGES)
    assert event.quantity == 3
    assert event.unit == "page"
    assert event.subject_type == "document"
    assert str(event.subject_id) == doc_id
    assert event.feature == "document_reading"
    assert event.ai_run_ids  # the reading's model runs, for internal cost
    assert event.idempotency_key == f"document_pages_read:extraction_run:{run_id}"
    body = (await client.get("/api/v1/ai/usage", headers=ws.headers())).json()
    pages = next(m for m in body["meters"] if m["meter"] == "document_pages_read")
    assert Decimal(str(pages["used"])) == 3
    assert pages["events"] == 1


@pytest.mark.usefixtures("worker")
async def test_a_used_up_pause_allowance_refuses_reading_and_closes_the_queued_one(
    client: httpx.AsyncClient,
    ws: Workspace,
    storage: ObjectStorage,
    queue: FakeTaskQueue,
    scripted: ScriptedProviders,
) -> None:
    await set_allowance(ws, PAGES, 3, AllowanceBehaviour.PAUSE)
    first = await rendered(client, ws, storage)
    waiting = await rendered(client, ws, storage)
    later = await rendered(client, ws, storage)
    waiting_run = await queue_reading(client, ws, waiting)  # queued before the allowance ran out

    run_id = await queue_reading(client, ws, first)
    await extraction_worker.run_extraction(ai_ctx(ws), run_id)
    assert await used(ws, PAGES) == 3
    calls = model_calls(scripted)

    refused = await client.post(f"/api/v1/documents/{later}/extract", headers=ws.headers())
    assert refused.status_code == 409
    details = refused.json()["details"]
    assert details["code"] == "ai_feature_disabled"
    assert details["feature"] == "document_reading"
    assert details["reason"] == "allowance_exhausted"
    # The worker hook after rendering does not queue a reading either.
    assert await queue_after_render(ai_ctx(ws), uuid.UUID(later), ws.sessions, queue) is None

    # The reading queued earlier closes `skipped`, without a model call.
    status = await extraction_worker.run_extraction(ai_ctx(ws), waiting_run)
    assert status is ExtractionStatus.SKIPPED
    closed = await run_status(client, ws, waiting)
    assert closed["status"] == "skipped"
    assert closed["reason"] == "allowance_exhausted"
    assert model_calls(scripted) == calls
    assert await used(ws, PAGES) == 3

    # The manual twin: fields typed by hand.
    r = await client.patch(
        f"/api/v1/documents/{later}/fields/goods.gross_weight_kg",
        json={"value": "12,540.00 KGS", "reason": "Entered by hand"},
        headers=ws.headers(),
    )
    assert r.status_code == 200, r.text
    # The owner was told at 100%.
    notices = await sql(ws, "SELECT title FROM notifications WHERE kind = 'ai_allowance'")
    assert ("Document pages read: this month's allowance is used up",) in [
        tuple(n) for n in notices
    ]


async def test_a_reading_cut_off_by_the_allowance_closes_skipped_without_a_model_call(
    client: httpx.AsyncClient,
    ws: Workspace,
    storage: ObjectStorage,
    queue: FakeTaskQueue,
    scripted: ScriptedProviders,
) -> None:
    """The allowance runs out after the worker's check: the router's backstop refuses before
    any provider call or `ai_runs` row, and the run closes like a queued one."""
    doc_id = await rendered(client, ws, storage)
    run_id = await queue_reading(client, ws, doc_id)
    await set_allowance(ws, PAGES, 0, AllowanceBehaviour.PAUSE)
    scripted.current = SYNTH.files["CI"]
    runner = gated_runner(ws, storage, queue, scripted.providers)
    assert await runner.run(ai_ctx(ws), run_id) is ExtractionStatus.SKIPPED
    assert model_calls(scripted) == 0
    assert (await run_status(client, ws, doc_id))["reason"] == "allowance_exhausted"
    assert await sql(ws, "SELECT 1 FROM ai_runs") == []
    assert await events(ws) == []


@pytest.mark.usefixtures("worker")
async def test_continue_records_overage_and_reading_carries_on(
    client: httpx.AsyncClient, ws: Workspace, storage: ObjectStorage
) -> None:
    await set_allowance(ws, PAGES, 4, AllowanceBehaviour.CONTINUE)
    for _ in range(2):
        doc_id = await rendered(client, ws, storage)
        run_id = await queue_reading(client, ws, doc_id)
        assert await extraction_worker.run_extraction(ai_ctx(ws), run_id) in (
            ExtractionStatus.SUCCEEDED,
            ExtractionStatus.NEEDS_REVIEW,
        )
    rows = await events(ws, PAGES)
    assert [e.overage_quantity for e in rows] == [Decimal(0), Decimal(2)]
    row = await monthly(ws, PAGES, rows[0].period)
    assert row is not None
    assert (row.quantity, row.overage_quantity) == (Decimal(6), Decimal(2))
    body = (await client.get("/api/v1/ai/usage", headers=ws.headers())).json()
    pages = next(m for m in body["meters"] if m["meter"] == "document_pages_read")
    assert Decimal(str(pages["overage"])) == 2
    assert pages["status"] == "exhausted"
    assert pages["paused"] is False
    features = (await client.get("/api/v1/ai/features", headers=ws.headers())).json()
    assert next(f for f in features["features"] if f["key"] == "document_reading")["enabled"]


# ---------------------------------------------------------------- AI off


async def test_ai_off_records_no_usage_and_the_manual_path_works(
    client: httpx.AsyncClient,
    ws: Workspace,
    storage: ObjectStorage,
    queue: FakeTaskQueue,
    scripted: ScriptedProviders,
) -> None:
    r = await client.put("/api/v1/ai/features/all", json={"enabled": False}, headers=ws.headers())
    assert r.status_code == 200, r.text
    doc_id = await rendered(client, ws, storage)
    assert await queue_after_render(ai_ctx(ws), uuid.UUID(doc_id), ws.sessions, queue) is None
    refused = await client.post(f"/api/v1/documents/{doc_id}/extract", headers=ws.headers())
    assert refused.status_code == 409
    assert refused.json()["details"]["reason"] == "ai_off_for_workspace"

    r = await client.patch(
        f"/api/v1/documents/{doc_id}/fields/goods.gross_weight_kg",
        json={"value": "12,540.00 KGS", "reason": "Entered by hand"},
        headers=ws.headers(),
    )
    assert r.status_code == 200, r.text
    assert r.json()["status"] == "corrected"

    body = (await client.get("/api/v1/ai/usage", headers=ws.headers())).json()
    assert all(Decimal(str(m["used"])) == 0 for m in body["meters"])
    assert all(m["events"] == 0 for m in body["meters"])
    assert await events(ws) == []
    assert model_calls(scripted) == 0

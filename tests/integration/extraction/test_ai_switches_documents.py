"""Document reading and the Document check with their AI switched off (ADR 0080): the document is
stored, rendered and filled in by hand; a queued reading is closed; the automatic check runs its
deterministic part only. No model is called (the fake providers' call logs stay empty)."""

from __future__ import annotations

import uuid
from typing import Any

import httpx
import pytest
from fastapi import FastAPI

from app.clients.queue.fake import FakeTaskQueue
from app.clients.storage.base import ObjectStorage
from app.core.extraction_constants import ExtractionStatus
from app.workers import extraction as extraction_worker
from app.workers.extraction import queue_after_render
from evals.suites.extraction.runner import ScriptedProviders
from evals.synth.generate import generate_shipment
from tests.integration.conftest import Workspace
from tests.integration.extraction.conftest import (
    ai_ctx,
    check_service,
    make_shipment_from,
    queued_runs,
    render,
    runner_for,
    upload,
    use_check_service,
)

SYNTH = generate_shipment(41, industry="chemicals", with_lc=False, degrade_share=0)
FEATURES = "/api/v1/ai/features"


async def switch(client: httpx.AsyncClient, ws: Workspace, key: str, on: bool) -> None:
    r = await client.put(f"{FEATURES}/{key}", json={"enabled": on}, headers=ws.headers())
    assert r.status_code == 200, r.text


def model_calls(scripted: ScriptedProviders) -> int:
    return sum(len(p.calls) for p in scripted.providers.values())  # type: ignore[attr-defined]


async def test_document_is_stored_rendered_and_entered_by_hand_with_reading_off(
    client: httpx.AsyncClient,
    ws: Workspace,
    storage: ObjectStorage,
    queue: FakeTaskQueue,
    scripted: ScriptedProviders,
) -> None:
    await switch(client, ws, "document_reading", False)
    doc = await upload(client, ws, SYNTH.files["CI"].pdf, type_code="CI")
    doc_id = str(doc["id"])
    assert await render(ws, storage, doc_id) == "rendered"
    # The worker hook after rendering does not queue a reading.
    assert await queue_after_render(ai_ctx(ws), uuid.UUID(doc_id), ws.sessions, queue) is None
    assert queued_runs(queue) == []

    detail = (await client.get(f"/api/v1/documents/{doc_id}", headers=ws.headers())).json()
    assert detail["render_status"] == "ready"
    page = await client.get(f"/api/v1/documents/{doc_id}/pages/1.png", headers=ws.headers())
    assert page.status_code == 307

    refused = await client.post(f"/api/v1/documents/{doc_id}/extract", headers=ws.headers())
    assert refused.status_code == 409
    assert refused.json()["details"]["code"] == "ai_feature_disabled"

    # The manual twin: key fields entered by hand.
    r = await client.patch(
        f"/api/v1/documents/{doc_id}/fields/goods.gross_weight_kg",
        json={"value": "12,540.00 KGS", "reason": "Entered by hand"},
        headers=ws.headers(),
    )
    assert r.status_code == 200, r.text
    assert r.json()["status"] == "corrected"
    fields = (await client.get(f"/api/v1/documents/{doc_id}/fields", headers=ws.headers())).json()
    assert "12,540.00 KGS" in str(fields)
    assert model_calls(scripted) == 0


async def test_a_queued_reading_is_closed_when_reading_is_turned_off(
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
    await switch(client, ws, "document_reading", False)

    monkeypatch.setattr(extraction_worker, "session_factory", lambda: ws.sessions)
    monkeypatch.setattr(
        extraction_worker,
        "build_runner",
        lambda sessions: runner_for(ws, storage, queue, scripted.providers),
    )
    status = await extraction_worker.run_extraction(ai_ctx(ws), uuid.UUID(r.json()["id"]))
    assert status is ExtractionStatus.SKIPPED
    run = (
        await client.get(f"/api/v1/documents/{doc['id']}/extraction", headers=ws.headers())
    ).json()
    assert run["status"] == "skipped"
    assert model_calls(scripted) == 0


async def test_automatic_check_is_deterministic_only_with_the_ai_review_off(
    client: httpx.AsyncClient,
    ws: Workspace,
    app: FastAPI,
    storage: ObjectStorage,
    queue: FakeTaskQueue,
    scripted: ScriptedProviders,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    wrong = generate_shipment(
        78, industry="textiles", with_lc=False, inject_kinds=["hs_on_bl"], degrade_share=0
    )
    sid = (await make_shipment_from(client, ws, wrong))["shipment"]
    use_check_service(app, ws, scripted.providers)
    bl = wrong.files["BL_DRAFT"]
    doc = await upload(client, ws, bl.pdf, type_code="BL_DRAFT", shipment_id=sid)
    assert await render(ws, storage, str(doc["id"])) == "rendered"
    r = await client.post(f"/api/v1/documents/{doc['id']}/extract", headers=ws.headers())
    scripted.current = bl
    runner = runner_for(ws, storage, queue, scripted.providers)
    assert await runner.run(ai_ctx(ws), uuid.UUID(r.json()["id"])) is ExtractionStatus.SUCCEEDED

    await switch(client, ws, "document_check", False)
    before = model_calls(scripted)
    monkeypatch.setattr(extraction_worker, "session_factory", lambda: ws.sessions)
    monkeypatch.setattr(
        extraction_worker,
        "build_check_workflow",
        lambda sessions: check_service(ws, scripted.providers),
    )
    blocking = await extraction_worker.run_check(ai_ctx(ws), uuid.UUID(sid))
    assert blocking >= 1
    assert model_calls(scripted) == before
    body = (await client.get("/api/v1/approvals", headers=ws.headers())).json()
    assert (body["items"] if isinstance(body, dict) else body) == []  # nothing drafted

    # The AI endpoint is refused; the manual twin works.
    ai = await client.post(f"/api/v1/shipments/{sid}/ai-check", headers=ws.headers())
    assert ai.status_code == 409
    manual = await client.post(f"/api/v1/shipments/{sid}/check-runs", headers=ws.headers())
    assert manual.status_code == 200, manual.text
    finding: dict[str, Any] = next(
        d for d in manual.json()["discrepancies"] if d["severity"] == "blocking"
    )
    assert finding["status"] == "open"

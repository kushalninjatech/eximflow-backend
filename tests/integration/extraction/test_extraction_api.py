"""Document reading API and runner on the real database: queueing rules, permissions, thresholds
(If-Match, calibration, auto-accept after calibration), masking, resume, deferral, OCR, human
statuses kept, and tenant isolation through the API."""

from __future__ import annotations

import uuid
from typing import Any

import httpx
import pytest
from sqlalchemy import text

from app.clients.llm.base import ProviderUnavailableError
from app.clients.llm.fake import FakeLLMProvider
from app.clients.ocr.base import OcrWord
from app.clients.ocr.fake import FakeOcr
from app.clients.queue.fake import FakeTaskQueue
from app.clients.storage.base import ObjectStorage
from app.core.constants import Role
from app.core.extraction_constants import ExtractionStatus
from app.db.session import tenant_session
from app.repositories.extraction import workflow_scope
from app.services.document_render_service import words_from_json
from app.workers.extraction import queue_after_render
from evals.suites.extraction.runner import ScriptedProviders
from evals.synth.generate import generate_shipment
from tests.integration.conftest import Workspace
from tests.integration.extraction.conftest import ai_ctx, queued_runs, render, runner_for, upload

SYNTH = generate_shipment(41, industry="chemicals", with_lc=False, degrade_share=0)
THRESHOLDS = "/api/v1/extraction/thresholds"


async def rendered(
    client: httpx.AsyncClient, ws: Workspace, storage: ObjectStorage, kind: str = "CI"
) -> str:
    doc = await upload(client, ws, SYNTH.files[kind].pdf, type_code=kind)
    assert await render(ws, storage, str(doc["id"])) == "rendered"
    return str(doc["id"])


async def extract(
    client: httpx.AsyncClient,
    ws: Workspace,
    storage: ObjectStorage,
    queue: FakeTaskQueue,
    scripted: ScriptedProviders,
    doc_id: str,
    kind: str = "CI",
    **kw: Any,
) -> dict[str, Any]:
    r = await client.post(f"/api/v1/documents/{doc_id}/extract", headers=ws.headers())
    assert r.status_code == 202, r.text
    scripted.current = SYNTH.files[kind]
    runner = runner_for(ws, storage, queue, kw.pop("providers", scripted.providers), **kw)
    await runner.run(ai_ctx(ws), uuid.UUID(r.json()["id"]))
    r = await client.get(f"/api/v1/documents/{doc_id}/extraction", headers=ws.headers())
    assert r.status_code == 200, r.text
    return dict(r.json())


# ---------------------------------------------------------------- queueing


async def test_extract_queues_one_run_and_returns_it_while_active(
    client: httpx.AsyncClient, ws: Workspace, storage: ObjectStorage, queue: FakeTaskQueue
) -> None:
    doc_id = await rendered(client, ws, storage)
    first = await client.post(f"/api/v1/documents/{doc_id}/extract", headers=ws.headers())
    second = await client.post(f"/api/v1/documents/{doc_id}/extract", headers=ws.headers())
    assert first.status_code == second.status_code == 202
    assert first.json()["id"] == second.json()["id"]
    assert len(queued_runs(queue)) == 1
    assert queue.enqueued[-1].queue.value == "ai_heavy"
    status = await client.get(f"/api/v1/documents/{doc_id}/extraction", headers=ws.headers())
    assert status.json()["status"] == "queued"


async def test_extract_needs_rendered_pages_and_an_existing_document(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    doc = await upload(client, ws, SYNTH.files["PL"].pdf, type_code="PL")
    r = await client.post(f"/api/v1/documents/{doc['id']}/extract", headers=ws.headers())
    assert r.status_code == 409
    r = await client.post(f"/api/v1/documents/{uuid.uuid4()}/extract", headers=ws.headers())
    assert r.status_code == 404
    r = await client.get(f"/api/v1/documents/{doc['id']}/extraction", headers=ws.headers())
    assert r.status_code == 404


async def test_viewers_cannot_queue_reading(
    client: httpx.AsyncClient, ws: Workspace, storage: ObjectStorage
) -> None:
    doc_id = await rendered(client, ws, storage)
    viewer = await ws.add_member(Role.VIEWER)
    r = await client.post(f"/api/v1/documents/{doc_id}/extract", headers=viewer)
    assert r.status_code == 403


async def test_other_tenants_see_nothing(
    client: httpx.AsyncClient,
    ws: Workspace,
    other_ws: Workspace,
    storage: ObjectStorage,
    queue: FakeTaskQueue,
    scripted: ScriptedProviders,
) -> None:
    doc_id = await rendered(client, ws, storage)
    await extract(client, ws, storage, queue, scripted, doc_id)
    for method, path in (
        ("post", f"/api/v1/documents/{doc_id}/extract"),
        ("get", f"/api/v1/documents/{doc_id}/extraction"),
    ):
        r = await client.request(method, path, headers=other_ws.headers())
        assert r.status_code == 404
    r = await client.put(
        f"{THRESHOLDS}/goods.hs_code", json={"threshold": "0.9"}, headers=ws.headers()
    )
    assert r.status_code == 200
    assert (await client.get(THRESHOLDS, headers=other_ws.headers())).json() == []


async def test_queue_after_render_skips_documents_that_are_not_for_reading(
    client: httpx.AsyncClient, ws: Workspace, storage: ObjectStorage, queue: FakeTaskQueue
) -> None:
    doc_id = await rendered(client, ws, storage)
    run_id = await queue_after_render(ai_ctx(ws), uuid.UUID(doc_id), ws.sessions, queue)
    assert run_id is not None
    assert queued_runs(queue) == [run_id]
    unrendered = await upload(client, ws, SYNTH.files["PL"].pdf, type_code="PL")
    assert (
        await queue_after_render(ai_ctx(ws), uuid.UUID(unrendered["id"]), ws.sessions, queue)
        is None
    )


# ---------------------------------------------------------------- thresholds


async def test_threshold_lifecycle_with_if_match(client: httpx.AsyncClient, ws: Workspace) -> None:
    h = ws.headers()
    r = await client.put(f"{THRESHOLDS}/goods.hs_code", json={"threshold": "0.97"}, headers=h)
    assert r.status_code == 200
    assert r.headers["ETag"] == 'W/"1"'
    assert r.json()["method"] == "manual"
    r = await client.put(f"{THRESHOLDS}/goods.hs_code", json={"threshold": "0.95"}, headers=h)
    assert r.status_code == 428
    r = await client.put(
        f"{THRESHOLDS}/goods.hs_code",
        json={"threshold": "0.95"},
        headers={**h, "If-Match": 'W/"7"'},
    )
    assert r.status_code == 412
    r = await client.put(
        f"{THRESHOLDS}/goods.hs_code",
        json={"threshold": "0.95"},
        headers={**h, "If-Match": 'W/"1"'},
    )
    assert r.status_code == 200
    assert r.json()["version"] == 2
    assert [t["field_key"] for t in (await client.get(THRESHOLDS, headers=h)).json()] == [
        "goods.hs_code"
    ]
    assert (
        await client.put(f"{THRESHOLDS}/no.such_field", json={"threshold": "0.9"}, headers=h)
    ).status_code == 404
    assert (await client.delete(f"{THRESHOLDS}/goods.hs_code", headers=h)).status_code == 204
    assert (await client.delete(f"{THRESHOLDS}/goods.hs_code", headers=h)).status_code == 404
    assert (await client.delete(f"{THRESHOLDS}/no.such_field", headers=h)).status_code == 404


async def test_only_admins_set_thresholds(client: httpx.AsyncClient, ws: Workspace) -> None:
    ops = await ws.add_member(Role.OPS)
    admin = await ws.add_member(Role.ADMIN)
    assert (await client.get(THRESHOLDS, headers=ops)).status_code == 403
    r = await client.put(f"{THRESHOLDS}/goods.hs_code", json={"threshold": "0.9"}, headers=admin)
    assert r.status_code == 200


async def test_calibration_stores_thresholds_only_where_precision_is_reached(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    good = [{"score": 0.6 + i / 250, "correct": True} for i in range(60)]
    noisy = [{"score": 0.9, "correct": i % 3 != 0} for i in range(60)]
    r = await client.post(
        f"{THRESHOLDS}/calibrate",
        json={
            "examples": {"goods.hs_code": good, "consignee.text": noisy, "no.such": good},
            "min_support": 50,
        },
        headers=ws.headers(),
    )
    assert r.status_code == 200, r.text
    body = r.json()
    [applied] = body["applied"]
    assert applied["field_key"] == "goods.hs_code"
    assert applied["method"] == "calibrated"
    assert float(applied["calibrated_precision"]) >= 0.995
    assert applied["support"] >= 50
    assert body["skipped"] == {"consignee.text": "target_not_reached", "no.such": "unknown_field"}
    # Calibrating again updates the same row.
    r = await client.post(
        f"{THRESHOLDS}/calibrate", json={"examples": {"goods.hs_code": good}}, headers=ws.headers()
    )
    assert r.json()["applied"][0]["version"] == 2


async def test_after_calibration_fields_auto_accept_and_keep_their_evidence(
    client: httpx.AsyncClient,
    ws: Workspace,
    storage: ObjectStorage,
    queue: FakeTaskQueue,
    scripted: ScriptedProviders,
) -> None:
    for key in ("invoice.number", "invoice.currency", "goods.hs_code", "goods.description"):
        r = await client.put(f"{THRESHOLDS}/{key}", json={"threshold": "0.6"}, headers=ws.headers())
        assert r.status_code == 200
    doc_id = await rendered(client, ws, storage)
    run = await extract(client, ws, storage, queue, scripted, doc_id)
    accepted = {f["key"] for f in run["fields"] if f["status"] == "auto_accepted"}
    assert {"invoice.number", "invoice.currency", "goods.description"} <= accepted
    assert run["auto_accepted"] == len(accepted)
    r = await client.get(f"/api/v1/documents/{doc_id}/fields", headers=ws.headers())
    fields = [f for g in r.json()["groups"] for f in g["fields"]]
    for f in fields:
        if f["status"] == "auto_accepted":
            assert f["evidence"][0]["bbox"] is not None
            assert f["confidence"] >= 0.6


# ---------------------------------------------------------------- runner behaviour


async def test_fields_a_person_confirmed_are_not_overwritten_by_a_rerun(
    client: httpx.AsyncClient,
    ws: Workspace,
    storage: ObjectStorage,
    queue: FakeTaskQueue,
    scripted: ScriptedProviders,
) -> None:
    doc_id = await rendered(client, ws, storage)
    await extract(client, ws, storage, queue, scripted, doc_id)
    url = f"/api/v1/documents/{doc_id}/fields/invoice.number"
    current = await client.get(f"/api/v1/documents/{doc_id}/fields", headers=ws.headers())
    field = next(
        f for g in current.json()["groups"] for f in g["fields"] if f["key"] == "invoice.number"
    )
    r = await client.patch(
        url,
        json={"value": "INV-PERSON-1"},
        headers={**ws.headers(), "If-Match": f'W/"{field["version"]}"'},
    )
    assert r.status_code == 200, r.text
    await extract(client, ws, storage, queue, scripted, doc_id)
    r = await client.get(f"/api/v1/documents/{doc_id}/fields", headers=ws.headers())
    field = next(f for g in r.json()["groups"] for f in g["fields"] if f["key"] == "invoice.number")
    assert field["value"] == "INV-PERSON-1"
    assert field["status"] == "corrected"


async def test_a_run_interrupted_after_a_step_resumes_from_its_checkpoint(
    client: httpx.AsyncClient,
    ws: Workspace,
    storage: ObjectStorage,
    queue: FakeTaskQueue,
    scripted: ScriptedProviders,
) -> None:
    doc_id = await rendered(client, ws, storage)
    r = await client.post(f"/api/v1/documents/{doc_id}/extract", headers=ws.headers())
    run_id = uuid.UUID(r.json()["id"])
    scripted.current = SYNTH.files["CI"]
    runner = runner_for(ws, storage, queue, scripted.providers)

    # A worker dies right after "extract": the run row holds the checkpoint.
    calls: list[str] = []
    original = runner._save

    async def crash_after_extract(ctx: Any, rid: uuid.UUID, step: str, state: Any) -> None:
        await original(ctx, rid, step, state)
        calls.append(step)
        if step == "extract":
            raise RuntimeError("worker lost")

    runner._save = crash_after_extract  # type: ignore[method-assign]
    with pytest.raises(RuntimeError):
        await runner.run(ai_ctx(ws), run_id)
    assert calls == ["load", "identify_type", "read_text", "extract"]
    # The failure path marks it failed; a redelivered task of a *running* run resumes instead.
    async with tenant_session(ai_ctx(ws), ws.sessions) as s:
        await s.execute(
            text("UPDATE extraction_runs SET status = 'running' WHERE id = :id"), {"id": run_id}
        )
    fresh = runner_for(ws, storage, queue, scripted.providers)
    before = sum(len(p.calls) for p in scripted.providers.values())  # type: ignore[attr-defined]
    assert await fresh.run(ai_ctx(ws), run_id) is ExtractionStatus.SUCCEEDED
    after = sum(len(p.calls) for p in scripted.providers.values())  # type: ignore[attr-defined]
    # Only the second opinion was asked after resuming: the extraction call wasn't repeated.
    tasks = [c.request.task for p in scripted.providers.values() for c in p.calls][before:]  # type: ignore[attr-defined]
    assert "document_fields" not in tasks
    assert after - before <= 2
    r = await client.get(f"/api/v1/documents/{doc_id}/extraction", headers=ws.headers())
    assert r.json()["status"] == "succeeded"
    assert r.json()["attempts"] == 2


async def test_providers_down_defer_and_a_later_attempt_succeeds(
    client: httpx.AsyncClient,
    ws: Workspace,
    storage: ObjectStorage,
    queue: FakeTaskQueue,
    scripted: ScriptedProviders,
) -> None:
    doc_id = await rendered(client, ws, storage)
    down = {
        name: FakeLLMProvider(provider_name=name).push(
            "document_fields", ProviderUnavailableError(name, "m", "503")
        )
        for name in ("anthropic", "openai", "google")
    }
    r = await client.post(f"/api/v1/documents/{doc_id}/extract", headers=ws.headers())
    run_id = uuid.UUID(r.json()["id"])
    runner = runner_for(ws, storage, queue, down)
    assert await runner.run(ai_ctx(ws), run_id) is ExtractionStatus.DEFERRED
    status = (
        await client.get(f"/api/v1/documents/{doc_id}/extraction", headers=ws.headers())
    ).json()
    assert status["status"] == "deferred"
    assert status["current_step"] is None
    scripted.current = SYNTH.files["CI"]
    assert await runner_for(ws, storage, queue, scripted.providers).run(ai_ctx(ws), run_id) is (
        ExtractionStatus.SUCCEEDED
    )
    # A finished run is not claimed again.
    assert await runner_for(ws, storage, queue, scripted.providers).run(ai_ctx(ws), run_id) is (
        ExtractionStatus.SKIPPED
    )
    assert await runner.run(ai_ctx(ws), uuid.uuid4()) is ExtractionStatus.SKIPPED


async def test_scans_are_read_with_ocr_words_saved_on_the_page(
    client: httpx.AsyncClient,
    ws: Workspace,
    storage: ObjectStorage,
    queue: FakeTaskQueue,
    scripted: ScriptedProviders,
) -> None:
    scan = generate_shipment(41, industry="chemicals", with_lc=False, degrade_share=1.0)
    f = scan.files["CI"]
    doc = await upload(client, ws, f.pdf, type_code="CI", filename="scan.pdf")
    assert await render(ws, storage, str(doc["id"])) == "rendered"
    async with tenant_session(ai_ctx(ws), ws.sessions) as s:
        key = (
            await s.execute(
                text("SELECT image_key FROM document_pages WHERE document_id = :d"),
                {"d": doc["id"]},
            )
        ).scalar_one()
    image = await storage.get(ai_ctx(ws), key)
    from app.clients.rendering.pdfium import PdfiumRenderer
    from tests.integration.extraction.conftest import LIMITS

    clean = [p async for p in PdfiumRenderer().render_pages(f.clean_pdf, "application/pdf", LIMITS)]
    ocr = FakeOcr().script(
        image, [OcrWord(w.text, w.x0, w.y0, w.x1, w.y1, w.line, 0.9) for w in clean[0].words]
    )
    r = await client.post(f"/api/v1/documents/{doc['id']}/extract", headers=ws.headers())
    scripted.current = f
    runner = runner_for(ws, storage, queue, scripted.providers, ocr=ocr)
    assert await runner.run(ai_ctx(ws), uuid.UUID(r.json()["id"])) is ExtractionStatus.SUCCEEDED
    run = (
        await client.get(f"/api/v1/documents/{doc['id']}/extraction", headers=ws.headers())
    ).json()
    assert run["text_mode"] == "ocr"
    assert all(f["evidence_source"] == "ocr" for f in run["fields"])
    async with tenant_session(ai_ctx(ws), ws.sessions) as s:
        words, has_text = (
            await s.execute(
                text("SELECT words, has_text_layer FROM document_pages WHERE document_id = :d"),
                {"d": doc["id"]},
            )
        ).one()
    assert not has_text
    assert words
    assert all("c" in w for w in words)
    assert words_from_json(words)[0].text
    r = await client.get(f"/api/v1/documents/{doc['id']}/fields", headers=ws.headers())
    boxed = [f for g in r.json()["groups"] for f in g["fields"] if f["evidence"][0]["bbox"]]
    assert boxed
    assert all(f["evidence"][0]["source"] == "ocr" for f in boxed)


async def test_bank_accounts_in_signals_are_masked_without_finance_access(
    client: httpx.AsyncClient,
    ws: Workspace,
    storage: ObjectStorage,
    queue: FakeTaskQueue,
    scripted: ScriptedProviders,
) -> None:
    doc_id = await rendered(client, ws, storage, "PAYMENT_ADVICE")
    run = await extract(client, ws, storage, queue, scripted, doc_id, "PAYMENT_ADVICE")
    account = next(f for f in run["fields"] if f["key"] == "payment.beneficiary_account")
    assert account["value"].startswith("SYNTH")  # the owner has finance access
    ops = await ws.add_member(Role.OPS)
    r = await client.get(f"/api/v1/documents/{doc_id}/extraction", headers=ops)
    masked = next(f for f in r.json()["fields"] if f["key"] == "payment.beneficiary_account")
    assert masked["value"].startswith("•")
    assert masked["normalized"] is None
    assert "SYNTH" not in (masked["quote"] or "")


async def test_the_workflow_scope_is_tenant_scoped(ws: Workspace, other_ws: Workspace) -> None:
    async with workflow_scope(ws.sessions)(ai_ctx(other_ws)) as r:
        assert await r.extraction.thresholds.all_thresholds() == []

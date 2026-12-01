"""End to end on real Postgres + RustFS: synthetic documents uploaded, rendered, read by the
ExtractionGraph (scripted models), checked by the CheckGraph, and the BL correction request
drafted into Approvals for the forwarder in master data (the M5 demo path)."""

from __future__ import annotations

import uuid

import httpx
import pytest
from fastapi import FastAPI
from sqlalchemy import text

from app.api.deps import get_object_storage
from app.clients.queue.fake import FakeTaskQueue
from app.clients.storage.base import ObjectStorage
from app.clients.storage.s3 import S3Storage
from app.core.config import Settings
from app.core.extraction_constants import ExtractionStatus
from app.db.session import tenant_session
from app.services.extraction_service import CHECK_TASK
from evals.suites.extraction.runner import ScriptedProviders
from evals.synth.generate import generate_shipment
from tests.integration.conftest import Workspace
from tests.integration.extraction.conftest import (
    ai_ctx,
    make_shipment_from,
    queued_runs,
    render,
    runner_for,
    upload,
    use_check_service,
)


@pytest.fixture(scope="module")
async def s3(stack_settings: Settings) -> S3Storage:
    storage = S3Storage(stack_settings)
    await storage.ensure_bucket()
    return storage


@pytest.fixture
def storage(s3: S3Storage) -> ObjectStorage:
    return s3


@pytest.fixture
def app(app: FastAPI, s3: S3Storage) -> FastAPI:
    app.dependency_overrides[get_object_storage] = lambda: s3
    return app


async def test_upload_read_check_and_draft_the_bl_correction(
    client: httpx.AsyncClient,
    ws: Workspace,
    app: FastAPI,
    storage: ObjectStorage,
    queue: FakeTaskQueue,
    scripted: ScriptedProviders,
) -> None:
    synth = generate_shipment(
        77, industry="textiles", with_lc=False, inject_kinds=["hs_on_bl"], degrade_share=0
    )
    ids = await make_shipment_from(client, ws, synth)
    sid = ids["shipment"]

    documents: dict[str, str] = {}
    for kind in ("CI", "PL", "BL_DRAFT"):
        doc = await upload(client, ws, synth.files[kind].pdf, type_code=kind, shipment_id=sid)
        documents[kind] = str(doc["id"])
        assert await render(ws, storage, documents[kind]) == "rendered"
        r = await client.post(f"/api/v1/documents/{documents[kind]}/extract", headers=ws.headers())
        assert r.status_code == 202, r.text
        assert r.json()["status"] == "queued"

    runner = runner_for(ws, storage, queue, scripted.providers)
    for kind, run_id in zip(("CI", "PL", "BL_DRAFT"), queued_runs(queue), strict=True):
        scripted.current = synth.files[kind]
        assert await runner.run(ai_ctx(ws), run_id) is ExtractionStatus.SUCCEEDED

    # Run status with every field's signals.
    r = await client.get(
        f"/api/v1/documents/{documents['BL_DRAFT']}/extraction", headers=ws.headers()
    )
    assert r.status_code == 200, r.text
    run = r.json()
    assert run["status"] == "succeeded"
    assert run["type_method"] == "declared"
    assert run["text_mode"] == "text"
    assert run["fields_written"] == len(run["fields"]) > 10
    assert all(f["evidence_found"] for f in run["fields"])
    assert all("not_calibrated" in f["review_reasons"] for f in run["fields"])
    assert run["ai_run_ids"]

    # The Document review screen shows them with boxes, all waiting for a person.
    r = await client.get(f"/api/v1/documents/{documents['BL_DRAFT']}/fields", headers=ws.headers())
    fields = [f for g in r.json()["groups"] for f in g["fields"]]
    assert {f["status"] for f in fields} == {"needs_review"}
    assert all(f["evidence"][0]["bbox"] is not None for f in fields)
    assert all(f["model"] == "claude-haiku-5-5" and f["prompt_version"] == "v1" for f in fields)

    # Every model call is on record (ai_runs / llm_calls) with the tenant.
    async with tenant_session(ai_ctx(ws), ws.sessions) as session:
        runs = (
            await session.execute(
                text("SELECT task, status FROM ai_runs WHERE id = ANY(:ids)"),
                {"ids": [uuid.UUID(i) for i in run["ai_run_ids"]]},
            )
        ).all()
        calls = (await session.execute(text("SELECT count(*) FROM llm_calls"))).scalar_one()
    assert {t for t, _ in runs} >= {"document_fields"}
    assert calls >= len(runs)

    # Writing the fields asked for the shipment's Document check.
    assert [t.payload["shipment_id"] for t in queue.enqueued if t.task == CHECK_TASK] == [sid] * 3

    use_check_service(app, ws, scripted.providers)
    r = await client.post(f"/api/v1/shipments/{sid}/ai-check", headers=ws.headers())
    assert r.status_code == 200, r.text
    result = r.json()
    blocking = {
        (d["rule_key"], d["subject_source"])
        for d in result["check_run"]["discrepancies"]
        if d["severity"] == "blocking"
    }
    assert blocking == {("hs.consistent", "BL_DRAFT")}
    [correction] = result["corrections"]
    assert correction["source"] == "BL_DRAFT"
    assert correction["document_id"] == documents["BL_DRAFT"]
    assert correction["approval_id"]
    assert correction["route"] == "require_approval"

    r = await client.get("/api/v1/approvals", headers=ws.headers())
    [approval] = [a for a in r.json()["items"] if a["id"] == correction["approval_id"]]
    assert approval["action_type"] == "request_amendment"
    assert approval["automation"] == "document_check"
    assert approval["recipient"]["party_id"] == ids["forwarder"]
    assert "HS code" in approval["payload"]["body"]
    assert approval["payload"]["attachments"] == [documents["BL_DRAFT"]]

    # Re-running finds the same discrepancy and proposes nothing new (dedupe key).
    r = await client.post(f"/api/v1/shipments/{sid}/ai-check", headers=ws.headers())
    assert r.json()["corrections"][0]["approval_id"] == correction["approval_id"]

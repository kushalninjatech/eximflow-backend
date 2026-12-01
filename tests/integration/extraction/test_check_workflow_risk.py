"""The Document check workflow (POST /shipments/{id}/check, and the worker after extraction) moves
shipment risk the way the glue path does (ADR 0041): blocking mismatches open -> risk `blocking`;
fixed -> back on track."""

from __future__ import annotations

import httpx
from fastapi import FastAPI

from app.clients.queue.fake import FakeTaskQueue
from app.clients.storage.base import ObjectStorage
from app.core.extraction_constants import ExtractionStatus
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


async def read_bl(
    client: httpx.AsyncClient,
    ws: Workspace,
    storage: ObjectStorage,
    queue: FakeTaskQueue,
    scripted: ScriptedProviders,
    sid: str,
    seed_file: object,
    pdf: bytes,
) -> None:
    doc = await upload(client, ws, pdf, type_code="BL_DRAFT", shipment_id=sid)
    assert await render(ws, storage, str(doc["id"])) == "rendered"
    before = set(queued_runs(queue))
    r = await client.post(f"/api/v1/documents/{doc['id']}/extract", headers=ws.headers())
    assert r.status_code == 202, r.text
    [run_id] = [x for x in queued_runs(queue) if x not in before]
    scripted.current = seed_file  # type: ignore[assignment]
    runner = runner_for(ws, storage, queue, scripted.providers)
    assert await runner.run(ai_ctx(ws), run_id) is ExtractionStatus.SUCCEEDED


async def test_check_workflow_sets_and_clears_blocking_risk(
    client: httpx.AsyncClient,
    ws: Workspace,
    app: FastAPI,
    storage: ObjectStorage,
    queue: FakeTaskQueue,
    scripted: ScriptedProviders,
) -> None:
    wrong = generate_shipment(
        78, industry="textiles", with_lc=False, inject_kinds=["hs_on_bl"], degrade_share=0
    )
    right = generate_shipment(
        78, industry="textiles", with_lc=False, inject_kinds=[], degrade_share=0
    )
    ids = await make_shipment_from(client, ws, wrong)
    sid = ids["shipment"]
    use_check_service(app, ws, scripted.providers)
    bl = wrong.files["BL_DRAFT"]
    await read_bl(client, ws, storage, queue, scripted, sid, bl, bl.pdf)

    r = await client.post(f"/api/v1/shipments/{sid}/ai-check", headers=ws.headers())
    assert r.status_code == 200, r.text
    detail = (await client.get(f"/api/v1/shipments/{sid}", headers=ws.headers())).json()
    assert detail["open_blocking_discrepancies"] >= 1
    assert detail["risk_level"] == "blocking"

    fixed = right.files["BL_DRAFT"]
    await read_bl(client, ws, storage, queue, scripted, sid, fixed, fixed.pdf)
    r = await client.post(f"/api/v1/shipments/{sid}/ai-check", headers=ws.headers())
    assert r.status_code == 200, r.text
    still = [
        d
        for d in r.json()["check_run"]["discrepancies"]
        if d["severity"] == "blocking" and d["status"] == "open"
    ]
    detail = (await client.get(f"/api/v1/shipments/{sid}", headers=ws.headers())).json()
    assert detail["open_blocking_discrepancies"] == len(still)
    assert not any(d["rule_key"] == "hs.consistent" for d in still)

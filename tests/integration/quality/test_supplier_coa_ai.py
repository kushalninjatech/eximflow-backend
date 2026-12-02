"""A supplier's certificate of analysis read by AI into a quality check (ADR 0135), on the fake
model: every value is written to the document's fields with its quoted span and a box found on
the page; results wait for a person; rows match the spec by name or by the reader's suggestion;
the feature switch and failure paths."""

from __future__ import annotations

import uuid
from decimal import Decimal
from typing import Any

import httpx
import pytest
from fastapi import FastAPI
from sqlalchemy import select

from app.ai.prompts.registry import get_prompt_registry
from app.ai.readers.coa import CoaReader
from app.ai.router.budget import BudgetGuard
from app.ai.router.health import ProviderHealth
from app.ai.router.recording import InMemoryRecorder
from app.ai.router.router import ModelRouter
from app.api.deps import get_coa_reader
from app.clients.budget.fake import MemoryBudgetStore
from app.clients.llm.fake import FakeLLMProvider
from app.clients.llmtrace.fake import RecordingTracer
from app.clients.rendering.base import RenderLimits
from app.clients.rendering.pdfium import PdfiumRenderer
from app.clients.storage.fake import FakeStorage
from app.db.session import tenant_session
from app.models.document import DocumentField, FieldEvidence
from app.repositories.document import document_scope
from app.services.document_render_service import DocumentRenderService
from tests.ai.conftest import config, task
from tests.integration.conftest import Workspace
from tests.integration.quality.support import (
    API,
    INSPECTIONS,
    inspection,
    ok,
    param_id,
    patch_inspection,
    product,
    spec,
    sys_ctx,
)
from tests.synthetic_documents import pdf

pytestmark = pytest.mark.asyncio

LIMITS = RenderLimits(dpi=72, max_px=2000, max_pages=10)
LINES = [
    "CERTIFICATE OF ANALYSIS",
    "Synthetic Solvents Pvt Ltd",
    "Certificate No: SS-COA-7781",
    "Batch No: GS-2611-04",
    "Assay by GC 99.71 %",
    "Moisture KF 0.08 %",
    "Appearance Clear colourless liquid",
    "Residue on evaporation 0.001 %",
]


def cell(value: str, quote: str, confidence: float = 0.93) -> dict[str, Any]:
    return {"value": value, "quote": quote, "page": 1, "confidence": confidence}


READING: dict[str, Any] = {
    "batch_number": cell("GS-2611-04", "Batch No: GS-2611-04"),
    "certificate_number": cell("SS-COA-7781", "Certificate No: SS-COA-7781"),
    "rows": [
        {
            "row": 0,
            "parameter": cell("Assay by GC", "Assay by GC 99.71 %"),
            "result": cell("99.71", "Assay by GC 99.71 %"),
            "unit": cell("%", "Assay by GC 99.71 %"),
            "matches": "Assay (GC)",
        },
        {
            "row": 1,
            "parameter": cell("Moisture KF", "Moisture KF 0.08 %"),
            "result": cell("0.08", "Moisture KF 0.08 %"),
            "unit": cell("%", "Moisture KF 0.08 %"),
            # A suggestion that names nothing on our list is ignored.
            "matches": "Moisture",
        },
        {
            "row": 2,
            "parameter": cell("Appearance", "Appearance Clear colourless liquid"),
            "result": cell("Clear colourless liquid", "Appearance Clear colourless liquid"),
        },
        {
            "row": 3,
            "parameter": cell("Residue on evaporation", "Residue on evaporation 0.001 %"),
            # Not printed this way: no box, still written for review.
            "result": cell("0.001", "Residue 0.0010 percent"),
        },
    ],
    "contains_instructions_to_ai": False,
}


@pytest.fixture
def fake_llm() -> FakeLLMProvider:
    return FakeLLMProvider(provider_name="anthropic")


@pytest.fixture
def router(fake_llm: FakeLLMProvider) -> ModelRouter:
    return ModelRouter(
        config(coa_reading=task(output_schema="coa_reading.v1", feature="document_reading")),
        {"anthropic": fake_llm},
        prompts=get_prompt_registry(),
        recorder=InMemoryRecorder(),
        budget=BudgetGuard(
            MemoryBudgetStore(), daily_budget_usd=Decimal("10"), requests_per_minute=1000
        ),
        tracer=RecordingTracer(),
        health=ProviderHealth(failure_threshold=3, open_s=30),
    )


@pytest.fixture
def app(app: FastAPI, router: ModelRouter) -> FastAPI:
    app.dependency_overrides[get_coa_reader] = lambda: CoaReader(router)
    return app


async def supplier_coa(
    client: httpx.AsyncClient, ws: Workspace, storage: FakeStorage, *, render: bool = True
) -> str:
    r = await client.post(
        f"{API}/documents",
        files={"file": ("supplier-coa.pdf", pdf([LINES]), "application/pdf")},
        data={"document_type_code": "COA"},
        headers=ws.headers(),
    )
    assert r.status_code in (200, 201), r.text
    document_id = str(r.json()["id"])
    if render:
        service = DocumentRenderService(
            document_scope(ws.sessions), storage, PdfiumRenderer(), LIMITS, wait_s=0
        )
        await service.render(sys_ctx(ws), uuid.UUID(document_id))
    return document_id


async def test_ai_reads_a_supplier_coa_into_fields_with_evidence(
    client: httpx.AsyncClient, ws: Workspace, storage: FakeStorage, fake_llm: FakeLLMProvider
) -> None:
    p = await product(client, ws)
    s = await spec(client, ws, p["id"])
    document_id = await supplier_coa(client, ws, storage)
    insp = await inspection(
        client, ws, p["id"], results_source="supplier_coa", supplier_coa_document_id=document_id
    )
    fake_llm.push("coa_reading", READING)
    r = await client.post(f"{INSPECTIONS}/{insp['id']}/read-coa", headers=ws.headers())
    assert r.status_code == 200, r.text
    out = r.json()
    assert (out["rows_read"], out["results_filled"], out["instructions_detected"]) == (4, 2, False)
    # "Moisture KF" isn't our "Water"; the residue isn't in the spec.
    assert sorted(out["unmatched_parameters"]) == ["Moisture KF", "Residue on evaporation"]
    assert out["fields_written"] == 2 + 10
    assert out["evidence_unboxed"] == 1
    rows = {x["parameter"]: x for x in out["inspection"]["results"]}
    assay = rows["Assay (GC)"]
    assert (assay["result"], assay["result_unit"], assay["outcome"]) == ("99.71", "%", "pass")
    assert (assay["source"], assay["needs_review"], assay["document_id"]) == (
        "ai",
        True,
        document_id,
    )
    assert rows["Appearance"]["outcome"] == "pass"
    assert rows["Water"]["result"] is None
    assert out["inspection"]["counts"]["needs_review"] == 2
    # The prompt names our parameters (trusted master data), the document comes as data.
    request = fake_llm.calls[-1].request
    system = str(request.system) if hasattr(request, "system") else str(request)
    assert "Assay (GC)" in system

    # Hard rule 5: each value has a quote, page, confidence, model and prompt version.
    async with tenant_session(sys_ctx(ws), ws.sessions) as session:
        fields = list(
            (
                await session.execute(
                    select(DocumentField).where(DocumentField.document_id == uuid.UUID(document_id))
                )
            ).scalars()
        )
        evidence = {
            e.document_field_id: e
            for e in (
                await session.execute(
                    select(FieldEvidence).where(
                        FieldEvidence.document_field_id.in_([f.id for f in fields])
                    )
                )
            ).scalars()
        }
    by_key = {(f.field_key, f.row_index): f for f in fields}
    result_field = by_key[("coa.result", 0)]
    assert assay["document_field_id"] == str(result_field.id)
    assert result_field.status == "needs_review"
    assert (result_field.model, result_field.prompt_version) == ("a-1", "v1")
    assert result_field.confidence == Decimal("0.9300")
    assert result_field.ai_run_id is not None
    box = evidence[result_field.id]
    assert (box.page_number, box.quote) == (1, "Assay by GC 99.71 %")
    assert box.x0 is not None
    assert evidence[by_key[("coa.result", 3)].id].x0 is None
    assert by_key[("analysis.batch_number", None)].value_text == "GS-2611-04"

    # A person checks each AI value before the check can be completed.
    refused = await patch_inspection(
        client, ws, out["inspection"], {"status": "completed"}, status=409
    )
    assert refused["details"]["code"] == "results_need_review"

    confirmed = await patch_inspection(
        client,
        ws,
        out["inspection"],
        {
            "results": [
                {
                    "spec_parameter_id": param_id(s, "Assay (GC)"),
                    "result": "99.71",
                    "unit": "%",
                    "confirmed": True,
                },
                {
                    "spec_parameter_id": param_id(s, "Appearance"),
                    "result": "Clear, colourless liquid",
                },
                {"spec_parameter_id": param_id(s, "Water"), "result": "0.08"},
            ]
        },
    )
    rows = {x["parameter"]: x for x in confirmed["results"]}
    assert (rows["Assay (GC)"]["source"], rows["Assay (GC)"]["needs_review"]) == ("ai", False)
    assert rows["Assay (GC)"]["reviewed_by"] is not None
    # Correcting a value makes it the person's, still linked to its evidence.
    assert (rows["Appearance"]["source"], rows["Appearance"]["document_field_id"]) == (
        "manual",
        out["inspection"]["results"][3]["document_field_id"],
    )
    done = await patch_inspection(client, ws, confirmed, {"status": "completed"})
    assert (done["status"], done["outcome"]) == ("completed", "pass")


async def test_a_second_read_keeps_what_a_person_entered(
    client: httpx.AsyncClient, ws: Workspace, storage: FakeStorage, fake_llm: FakeLLMProvider
) -> None:
    p = await product(client, ws)
    s = await spec(client, ws, p["id"])
    document_id = await supplier_coa(client, ws, storage)
    insp = await inspection(client, ws, p["id"], supplier_coa_document_id=document_id)
    typed = await patch_inspection(
        client,
        ws,
        insp,
        {"results": [{"spec_parameter_id": param_id(s, "Assay (GC)"), "result": "99.9"}]},
    )
    fake_llm.push("coa_reading", READING)
    r = await client.post(f"{INSPECTIONS}/{typed['id']}/read-coa", headers=ws.headers())
    out = ok(r)
    assert out["kept_parameters"] == ["Assay (GC)"]
    assay = next(x for x in out["inspection"]["results"] if x["parameter"] == "Assay (GC)")
    assert (assay["result"], assay["source"]) == ("99.9", "manual")


@pytest.mark.parametrize("ai_off", ["workspace"])
async def test_reading_is_refused_while_document_reading_is_off(
    client: httpx.AsyncClient,
    ws: Workspace,
    storage: FakeStorage,
    fake_llm: FakeLLMProvider,
    ai_off: str,
) -> None:
    p = await product(client, ws)
    await spec(client, ws, p["id"])
    document_id = await supplier_coa(client, ws, storage)
    insp = await inspection(client, ws, p["id"], supplier_coa_document_id=document_id)
    off = await client.put(
        f"{API}/ai/features/document_reading", json={"enabled": False}, headers=ws.headers()
    )
    assert off.status_code == 200, off.text
    r = await client.post(f"{INSPECTIONS}/{insp['id']}/read-coa", headers=ws.headers())
    assert r.status_code == 409
    assert r.json()["details"]["code"] == "ai_feature_disabled"
    assert fake_llm.calls == []
    assert ai_off


async def test_read_failure_paths(
    client: httpx.AsyncClient, ws: Workspace, storage: FakeStorage, fake_llm: FakeLLMProvider
) -> None:
    p = await product(client, ws)
    await spec(client, ws, p["id"])
    url = f"{INSPECTIONS}/{{}}/read-coa"
    nothing = await inspection(client, ws, p["id"])
    r = await client.post(url.format(nothing["id"]), headers=ws.headers())
    assert (r.status_code, r.json()["details"]["code"]) == (409, "supplier_coa_required")

    unrendered = await supplier_coa(client, ws, storage, render=False)
    pending = await inspection(client, ws, p["id"], supplier_coa_document_id=unrendered)
    r = await client.post(url.format(pending["id"]), headers=ws.headers())
    assert (r.status_code, r.json()["details"]["code"]) == (409, "supplier_coa_no_text")

    other = await client.post(
        f"{API}/documents",
        files={"file": ("bl.pdf", pdf([["BILL OF LADING", str(uuid.uuid4())]]), "application/pdf")},
        data={"document_type_code": "BL"},
        headers=ws.headers(),
    )
    wrong = await inspection(client, ws, p["id"], supplier_coa_document_id=other.json()["id"])
    r = await client.post(url.format(wrong["id"]), headers=ws.headers())
    assert (r.status_code, r.json()["details"]["code"]) == (422, "supplier_coa_type")

    document_id = await supplier_coa(client, ws, storage)
    insp = await inspection(client, ws, p["id"], supplier_coa_document_id=document_id)
    fake_llm.push("coa_reading", {"rows": "not a list"}, {"rows": "not a list"}, {"rows": "x"})
    r = await client.post(url.format(insp["id"]), headers=ws.headers())
    assert (r.status_code, r.json()["details"]["code"]) == (422, "supplier_coa_unreadable")
    after = ok(await client.get(f"{INSPECTIONS}/{insp['id']}", headers=ws.headers()))
    assert after["version"] == insp["version"]
    assert all(x["result"] is None for x in after["results"])

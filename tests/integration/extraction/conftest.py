"""Fixtures for document reading and the document check on the real test database.

Models are the scripted fake providers (answers from the synthetic ground truth); everything else
is real: Postgres with RLS, PDFium rendering, the router recording `ai_runs`/`llm_calls`, the
check engine and the approval service. Storage is fake by default and RustFS where a test asks.
"""

from __future__ import annotations

import uuid
from collections.abc import Mapping
from contextlib import AbstractAsyncContextManager
from decimal import Decimal
from typing import Any

import httpx
import pytest
from fastapi import FastAPI

from app.ai.prompts.registry import get_prompt_registry
from app.ai.readers.documents import NameEquivalenceReader
from app.ai.router.budget import BudgetGuard
from app.ai.router.config import get_router_config
from app.ai.router.router import ModelRouter
from app.api.deps import get_check_workflow_service, get_object_storage, get_queue
from app.clients.budget.fake import MemoryBudgetStore
from app.clients.llm.base import LLMProvider
from app.clients.ocr.base import OcrEngine
from app.clients.queue.fake import FakeTaskQueue
from app.clients.rendering.base import RenderLimits
from app.clients.rendering.pdfium import PdfiumRenderer
from app.clients.storage.base import ObjectStorage
from app.clients.storage.fake import FakeStorage
from app.core.constants import ActorType
from app.core.tenancy import TenantContext
from app.repositories.ai_run import AIRunRepositories, ai_run_repositories
from app.repositories.document import document_scope
from app.repositories.extraction import workflow_scope
from app.services.ai_run_service import AIRunService
from app.services.approval_service import ApprovalSettings
from app.services.check_workflow_service import CheckWorkflowService
from app.services.document_render_service import DocumentRenderService, RenderOutcome
from app.services.extraction_service import EXTRACTION_TASK, ExtractionRunner, readers_for
from evals.suites.extraction.runner import ScriptedProviders
from evals.synth.generate import SynthShipment
from tests.integration.conftest import Workspace

LIMITS = RenderLimits(dpi=72, max_px=2000, max_pages=10)
EQUIVALENT = {
    "kind": "name",
    "equivalent": False,
    "explanation": "Different legal form: not the same company.",
    "confidence": 0.9,
}


@pytest.fixture
def queue() -> FakeTaskQueue:
    return FakeTaskQueue()


@pytest.fixture
def storage() -> ObjectStorage:
    return FakeStorage()


@pytest.fixture
def scripted() -> ScriptedProviders:
    return ScriptedProviders(seed=3, misread_rate=0.0)


def ai_ctx(ws: Workspace) -> TenantContext:
    return TenantContext(tenant_id=ws.tenant_id, actor_type=ActorType.AI)


def router_for(ws: Workspace, providers: Mapping[str, LLMProvider]) -> ModelRouter:
    """The real router recording into the test database."""

    def scope(ctx: TenantContext) -> AbstractAsyncContextManager[AIRunRepositories]:
        return ai_run_repositories(ctx, ws.sessions)

    return ModelRouter(
        get_router_config(),
        providers,
        prompts=get_prompt_registry(),
        recorder=AIRunService(scope),
        budget=BudgetGuard(
            MemoryBudgetStore(), daily_budget_usd=Decimal("100"), requests_per_minute=100_000
        ),
    )


def runner_for(
    ws: Workspace,
    storage: ObjectStorage,
    queue: FakeTaskQueue,
    providers: Mapping[str, LLMProvider],
    *,
    ocr: OcrEngine | None = None,
) -> ExtractionRunner:
    return ExtractionRunner(
        workflow_scope(ws.sessions),
        storage,
        queue,
        readers_for(router_for(ws, providers)),
        ocr=ocr,
    )


def check_service(ws: Workspace, providers: Mapping[str, LLMProvider]) -> CheckWorkflowService:
    return CheckWorkflowService(
        workflow_scope(ws.sessions),
        NameEquivalenceReader(router_for(ws, providers)),
        approvals=ApprovalSettings(),
    )


@pytest.fixture
def app(
    app: FastAPI, queue: FakeTaskQueue, storage: ObjectStorage, scripted: ScriptedProviders
) -> FastAPI:
    app.dependency_overrides[get_queue] = lambda: queue
    app.dependency_overrides[get_object_storage] = lambda: storage
    return app


def use_check_service(app: FastAPI, ws: Workspace, providers: Mapping[str, LLMProvider]) -> None:
    app.dependency_overrides[get_check_workflow_service] = lambda: check_service(ws, providers)


async def render(ws: Workspace, storage: ObjectStorage, document_id: str) -> RenderOutcome:
    service = DocumentRenderService(
        document_scope(ws.sessions), storage, PdfiumRenderer(), LIMITS, wait_s=0
    )
    return await service.render(
        TenantContext(tenant_id=ws.tenant_id, actor_type=ActorType.SYSTEM),
        uuid.UUID(document_id),
    )


async def upload(
    client: httpx.AsyncClient,
    ws: Workspace,
    data: bytes,
    *,
    type_code: str,
    shipment_id: str | None = None,
    filename: str | None = None,
) -> dict[str, Any]:
    form = {"document_type_code": type_code}
    if shipment_id:
        form["shipment_id"] = shipment_id
    r = await client.post(
        "/api/v1/documents",
        files={"file": (filename or f"{type_code}.pdf", data, "application/pdf")},
        data=form,
        headers=ws.headers(),
    )
    assert r.status_code in (200, 201), r.text
    return dict(r.json())


def queued_runs(queue: FakeTaskQueue) -> list[uuid.UUID]:
    return [
        uuid.UUID(str(t.payload["run_id"])) for t in queue.enqueued if t.task == EXTRACTION_TASK
    ]


async def make_shipment_from(
    client: httpx.AsyncClient, ws: Workspace, s: SynthShipment, *, forwarder_contact: bool = True
) -> dict[str, str]:
    """The shipment's master data through the API, matching the synthetic documents."""
    m = s.master
    h = ws.headers()

    async def party(name: str, roles: list[str], country: str) -> str:
        r = await client.post(
            "/api/v1/parties",
            json={"legal_name": name, "roles": roles, "country": country},
            headers=h,
        )
        assert r.status_code == 201, r.text
        return str(r.json()["id"])

    customer = await party(m.consignee.name, ["customer"], m.pod.country)
    shipper = await party(m.shipper.name, ["supplier"], m.pol.country)
    forwarder = await party(m.forwarder, ["freight_forwarder"], m.pol.country)
    if forwarder_contact:
        r = await client.post(
            f"/api/v1/parties/{forwarder}/contacts",
            json={
                "name": "Synthetic Ops Desk",
                "email": "ops@forwarder.example",
                "is_primary": True,
            },
            headers=h,
        )
        assert r.status_code == 201, r.text
    r = await client.post(
        "/api/v1/shipments",
        json={
            "customer_id": customer,
            "shipper_id": shipper,
            "consignee_text": m.consignee.name,
            "notify_text": m.notify.name,
            "destination_country": m.pod.country,
            "origin_country": m.pol.country,
            "pol": m.pol.locode,
            "pod": m.pod.locode,
            "incoterm": m.incoterm,
            "payment_method": "open_account",
        },
        headers=h,
    )
    assert r.status_code == 201, r.text
    sid = str(r.json()["id"])
    for ln in m.lines:
        r = await client.post(
            f"/api/v1/shipments/{sid}/lines",
            json={
                "description": ln.product.description,
                "hs_code": ln.product.hs_code,
                "quantity": str(ln.quantity),
                "quantity_unit": "KGM",
                "packages_count": ln.packages,
                "net_weight": str(ln.net_kg),
                "gross_weight": str(ln.gross_kg),
                "weight_unit": "KGM",
                "value_amount": str(ln.amount),
                "value_currency": m.currency,
            },
            headers=h,
        )
        assert r.status_code == 201, r.text
    r = await client.post(
        f"/api/v1/shipments/{sid}/bookings",
        json={
            "forwarder_id": forwarder,
            "booking_number": m.booking_number,
            "vessel_name": m.vessel,
            "voyage_no": m.voyage,
            "etd": f"{m.etd.isoformat()}T12:00:00+00:00",
            "eta": f"{m.eta.isoformat()}T12:00:00+00:00",
        },
        headers=h,
    )
    assert r.status_code == 201, r.text
    booking = str(r.json()["id"])
    for c in m.containers:
        r = await client.post(
            f"/api/v1/shipments/{sid}/containers",
            json={
                "booking_id": booking,
                "container_number": c.number,
                "size_type": c.size_type,
                "seal_numbers": [c.seal],
            },
            headers=h,
        )
        assert r.status_code == 201, r.text
    return {"shipment": sid, "forwarder": forwarder, "booking": booking}

"""Fixtures for the documents module on the real test database.

Storage, the task queue and the virus scanner are fakes by default (RustFS has its own tests);
rendering uses the real PDFium renderer on synthetic files.
"""

from __future__ import annotations

import uuid
from collections.abc import Sequence
from typing import Any

import httpx
import pytest
from fastapi import FastAPI

from app.api.deps import get_object_storage, get_queue, get_upload_scanner
from app.clients.queue.fake import FakeTaskQueue
from app.clients.rendering.base import DocumentRenderer, RenderLimits
from app.clients.rendering.pdfium import PdfiumRenderer
from app.clients.scanning.fake import FakeScanner
from app.clients.storage.base import ObjectStorage
from app.clients.storage.fake import FakeStorage
from app.core.constants import ActorType
from app.core.tenancy import TenantContext
from app.db.session import tenant_session
from app.repositories.document import DocumentRepositories, document_scope
from app.schemas.document import ExtractedFieldIn, ExtractionWriteResult
from app.services.document_field_service import DocumentFieldService
from app.services.document_render_service import DocumentRenderService, RenderOutcome
from tests.integration.conftest import Workspace
from tests.synthetic_documents import pdf

URL = "/api/v1/documents"
LIMITS = RenderLimits(dpi=72, max_px=2000, max_pages=20)


@pytest.fixture
def queue() -> FakeTaskQueue:
    return FakeTaskQueue()


@pytest.fixture
def storage() -> FakeStorage:
    return FakeStorage()


@pytest.fixture
def scanner() -> FakeScanner:
    return FakeScanner()


@pytest.fixture
def app(app: FastAPI, queue: FakeTaskQueue, storage: FakeStorage, scanner: FakeScanner) -> FastAPI:
    app.dependency_overrides[get_queue] = lambda: queue
    app.dependency_overrides[get_object_storage] = lambda: storage
    app.dependency_overrides[get_upload_scanner] = lambda: scanner
    return app


async def upload(
    client: httpx.AsyncClient,
    ws: Workspace,
    data: bytes | None = None,
    *,
    filename: str = "bl-draft.pdf",
    headers: dict[str, str] | None = None,
    **form: Any,
) -> httpx.Response:
    fields = {k: str(v) for k, v in form.items() if v is not None}
    return await client.post(
        URL,
        files={"file": (filename, pdf() if data is None else data, "application/pdf")},
        data=fields,
        headers=headers or ws.headers(),
    )


async def uploaded(
    client: httpx.AsyncClient, ws: Workspace, data: bytes | None = None, **form: Any
) -> dict[str, Any]:
    r = await upload(client, ws, data, **form)
    assert r.status_code == 201, r.text
    body: dict[str, Any] = r.json()
    return body


def ctx_for(ws: Workspace, actor: ActorType = ActorType.HUMAN) -> TenantContext:
    return TenantContext(
        tenant_id=ws.tenant_id,
        actor_type=actor,
        actor_id=ws.owner_id if actor is ActorType.HUMAN else None,
    )


async def render(
    ws: Workspace,
    storage: ObjectStorage,
    document_id: str | uuid.UUID,
    renderer: DocumentRenderer | None = None,
    *,
    limits: RenderLimits = LIMITS,
) -> RenderOutcome:
    service = DocumentRenderService(
        document_scope(ws.sessions), storage, renderer or PdfiumRenderer(), limits, wait_s=0
    )
    return await service.render(ctx_for(ws), uuid.UUID(str(document_id)))


async def extract(
    ws: Workspace, document_id: str | uuid.UUID, items: Sequence[dict[str, Any]]
) -> ExtractionWriteResult:
    ctx = ctx_for(ws, ActorType.AI)
    async with tenant_session(ctx, ws.sessions) as session:
        service = DocumentFieldService(ctx, DocumentRepositories.for_session(session))
        return await service.write_extracted(
            uuid.UUID(str(document_id)), [ExtractedFieldIn.model_validate(i) for i in items]
        )


def item(key: str, value: str, quote: str | None = None, **overrides: Any) -> dict[str, Any]:
    body: dict[str, Any] = {
        "field_key": key,
        "value": value,
        "confidence": "0.95",
        "model": "claude-haiku-5-5",
        "prompt_version": "extract.bl_draft@1",
        "evidence": [{"page_number": 1, "quote": quote or value, "source": "text"}],
    }
    body.update(overrides)
    return body

"""Shared wiring for the cross-module end-to-end tests: RustFS storage, Qdrant vectors, the Smart
inbox on scripted fake models, the extraction runner on scripted providers answering from the
synthetic ground truth, and HTTP helpers. Everything is synthetic (evals/synth)."""

from __future__ import annotations

import uuid
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from typing import Any

import httpx
from sqlalchemy import text

from app.ai.readers.intake import IntakeClassifyReader, RequirementExtractReader, TranslationReader
from app.clients.composio.fake import FakeComposioClient
from app.clients.embeddings.fake import FakeEmbeddings
from app.clients.messaging.fake import FakeMessagingSender
from app.clients.queue.fake import FakeTaskQueue
from app.clients.ratelimit.fake import MemoryRateLimiter
from app.clients.scanning.fake import FakeScanner
from app.clients.storage.base import ObjectStorage
from app.clients.vectors.base import VectorStore
from app.core.constants import ActorType
from app.core.integration_constants import IntegrationProvider, ThreadChannel
from app.core.tenancy import TenantContext
from app.db.session import tenant_session
from app.db.vectors import VectorRepository
from app.repositories.document import DocumentRepositories
from app.services.document_service import DocumentService, DocumentSettings
from app.services.intake.normalize import AttachmentRef, NormalizedMessage
from app.services.intake_graph import IntakeGraph, IntakeOutcome
from app.services.intake_service import IntakeService
from app.services.outbox_dispatcher import DispatchReport, OutboxDispatcher
from app.services.product_index_service import ProductIndexService
from app.services.requirement_analysis_service import RequirementAnalysisService
from tests.intake_fixtures import IntakeHarness, intake_harness
from tests.integration.conftest import Workspace

API = "/api/v1"
DIMS = 16  # the shared Qdrant test container's collections (see tests/integration/purser)


def sys_ctx(ws: Workspace) -> TenantContext:
    return TenantContext(tenant_id=ws.tenant_id, actor_type=ActorType.SYSTEM)


def ai_ctx(ws: Workspace) -> TenantContext:
    return TenantContext(tenant_id=ws.tenant_id, actor_type=ActorType.AI)


def if_match(headers: dict[str, str], version: int) -> dict[str, str]:
    return {**headers, "If-Match": f'W/"{version}"'}


async def call(
    client: httpx.AsyncClient,
    method: str,
    url: str,
    headers: dict[str, str],
    body: dict[str, Any] | None = None,
    code: int = 200,
) -> Any:
    r = await client.request(method, url, json=body, headers=headers)
    assert r.status_code == code, f"{method} {url}: {r.status_code} {r.text}"
    return r.json() if r.content else None


async def post(
    client: httpx.AsyncClient,
    ws: Workspace,
    url: str,
    body: dict[str, Any] | None = None,
    code: int = 201,
    headers: dict[str, str] | None = None,
) -> Any:
    return await call(client, "POST", url, headers or ws.headers(), body, code)


async def get(
    client: httpx.AsyncClient, ws: Workspace, url: str, headers: dict[str, str] | None = None
) -> Any:
    return await call(client, "GET", url, headers or ws.headers())


async def rows(ws: Workspace, sql: str, **params: Any) -> list[Any]:
    async with tenant_session(sys_ctx(ws), ws.sessions) as s:
        return list((await s.execute(text(sql), params)).all())


@dataclass
class Inbox:
    """The Smart inbox wired to RustFS (bodies, attachments) and Qdrant (product index)."""

    ws: Workspace
    storage: ObjectStorage
    vectors: VectorStore
    queue: FakeTaskQueue
    harness: IntakeHarness = field(default_factory=intake_harness)
    counter: int = 0

    @property
    def ctx(self) -> TenantContext:
        return sys_ctx(self.ws)

    def products(self) -> ProductIndexService:
        return ProductIndexService(VectorRepository(self.vectors), FakeEmbeddings(dimensions=DIMS))

    def documents(self, ctx: TenantContext, repos: DocumentRepositories) -> DocumentService:
        return DocumentService(
            ctx,
            repos,
            self.storage,
            FakeScanner(),
            self.queue,
            DocumentSettings(max_bytes=10 * 1024 * 1024, signed_url_ttl=timedelta(minutes=5)),
        )

    def analyser(self) -> RequirementAnalysisService:
        return RequirementAnalysisService(
            self.ws.sessions,
            storage=self.storage,
            reader=RequirementExtractReader(self.harness.router),
            products=self.products(),
        )

    def graph(self) -> IntakeGraph:
        return IntakeGraph(
            self.ws.sessions,
            storage=self.storage,
            translator=TranslationReader(self.harness.router),
            classifier=IntakeClassifyReader(self.harness.router),
            documents=self.documents,
            requirements=self.analyser(),
        )

    async def receive(
        self,
        text_body: str,
        *,
        sender: str,
        subject: str,
        sent_at: datetime,
        attachments: tuple[tuple[str, str, bytes], ...] = (),
        thread: str | None = None,
    ) -> IntakeOutcome:
        """One inbound email: stored (body + attachments to RustFS), then the IntakeGraph."""
        self.counter += 1
        msg = NormalizedMessage(
            provider=IntegrationProvider.GMAIL,
            channel=ThreadChannel.EMAIL,
            provider_message_id=f"e2e-{uuid.uuid4().hex[:10]}",
            external_thread_id=thread or f"t-{uuid.uuid4().hex[:8]}",
            subject=subject,
            from_address=sender,
            from_name=None,
            to=(),
            cc=(),
            sent_at=sent_at,
            text=text_body,
            html=None,
            attachments=tuple(
                AttachmentRef(name, mime, len(data), None, data) for name, mime, data in attachments
            ),
        )
        stored = await IntakeService(
            self.ws.sessions, storage=self.storage, composio=FakeComposioClient()
        ).ingest(self.ctx, msg, connection_id=None, account_id=None)
        assert stored.message_id is not None
        return await self.graph().run(self.ctx, stored.message_id)


async def dispatch(ws: Workspace, sender: FakeMessagingSender) -> DispatchReport:
    """One outbox pass for the tenant (what the worker does)."""
    return await OutboxDispatcher.on_sessions(
        ws.sessions, sender, MemoryRateLimiter()
    ).dispatch_tenant(ws.tenant_id)

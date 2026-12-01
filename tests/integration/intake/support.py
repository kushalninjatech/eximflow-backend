"""Builders for Smart inbox integration tests: the synthetic world, ingest + intake runs, fakes."""

from __future__ import annotations

import uuid
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from typing import Any

from evals.suites.intake.runner import Seeded, seed_world
from evals.synth.messages import SynthWorld, generate
from sqlalchemy import select

from app.ai.readers.intake import IntakeClassifyReader, RequirementExtractReader, TranslationReader
from app.clients.composio.fake import FakeComposioClient
from app.clients.embeddings.fake import FakeEmbeddings
from app.clients.queue.fake import FakeTaskQueue
from app.clients.scanning.fake import FakeScanner
from app.clients.storage.fake import FakeStorage
from app.clients.vectors.fake import FakeVectorStore
from app.core.constants import ActorType
from app.core.integration_constants import IntegrationProvider, ThreadChannel
from app.core.tenancy import TenantContext
from app.db.session import tenant_session
from app.db.vectors import VectorRepository, ensure_vector_collections
from app.models.approval import Approval
from app.models.intake import Commitment, MessageAnalysis
from app.models.message import MessageThread
from app.repositories.document import DocumentRepositories
from app.services.document_service import DocumentService, DocumentSettings
from app.services.intake.normalize import AttachmentRef, NormalizedMessage
from app.services.intake_graph import IntakeGraph, IntakeOutcome
from app.services.intake_service import IngestOutcome, IntakeService
from app.services.product_index_service import ProductIndexService
from app.services.requirement_analysis_service import RequirementAnalysisService
from tests.intake_fixtures import IntakeHarness, intake_harness
from tests.integration.conftest import Workspace

PDF = b"%PDF-1.4\n1 0 obj<<>>endobj\ntrailer<<>>\n%%EOF\n"
SENT = datetime(2026, 11, 30, 9, 15, tzinfo=UTC)
WORLD = generate()

FORWARDER = "kiran@bluewave-log.example"
ANNA = "anna@rheinchemie-synth.example"


def ctx_of(ws: Workspace) -> TenantContext:
    return TenantContext(tenant_id=ws.tenant_id, actor_type=ActorType.SYSTEM)


@dataclass
class Env:
    ws: Workspace
    world: SynthWorld
    seeded: Seeded
    harness: IntakeHarness
    storage: FakeStorage = field(default_factory=FakeStorage)
    queue: FakeTaskQueue = field(default_factory=FakeTaskQueue)
    vectors: FakeVectorStore = field(default_factory=FakeVectorStore)
    embeddings: FakeEmbeddings = field(default_factory=FakeEmbeddings)
    counter: int = 0

    @property
    def ctx(self) -> TenantContext:
        return ctx_of(self.ws)

    def documents(self, ctx: TenantContext, repos: DocumentRepositories) -> DocumentService:
        return DocumentService(
            ctx,
            repos,
            self.storage,
            FakeScanner(),
            self.queue,
            DocumentSettings(max_bytes=10 * 1024 * 1024, signed_url_ttl=timedelta(minutes=5)),
        )

    def products(self) -> ProductIndexService:
        return ProductIndexService(VectorRepository(self.vectors), self.embeddings)

    def analyser(self) -> RequirementAnalysisService:
        return RequirementAnalysisService(
            self.ws.sessions,
            storage=self.storage,
            reader=RequirementExtractReader(self.harness.router),
            products=self.products(),
        )

    def graph(self, *, requirements: bool = False) -> IntakeGraph:
        return IntakeGraph(
            self.ws.sessions,
            storage=self.storage,
            translator=TranslationReader(self.harness.router),
            classifier=IntakeClassifyReader(self.harness.router),
            documents=self.documents,
            requirements=self.analyser() if requirements else None,
        )

    async def ingest(
        self,
        text: str,
        *,
        sender: str = FORWARDER,
        subject: str | None = None,
        channel: ThreadChannel = ThreadChannel.EMAIL,
        attachments: tuple[tuple[str, str, bytes], ...] = (),
        thread: str | None = None,
        sent_at: datetime = SENT,
    ) -> IngestOutcome:
        self.counter += 1
        whatsapp = channel is ThreadChannel.WHATSAPP
        msg = NormalizedMessage(
            provider=IntegrationProvider.WHATSAPP if whatsapp else IntegrationProvider.GMAIL,
            channel=channel,
            provider_message_id=f"it-{uuid.uuid4().hex[:10]}",
            external_thread_id=thread or f"t-{uuid.uuid4().hex[:8]}",
            subject=subject,
            from_address=sender,
            from_name=None,
            to=(),
            cc=(),
            sent_at=sent_at + timedelta(minutes=self.counter),
            text=text,
            html=None,
            attachments=tuple(
                AttachmentRef(name, mime, len(data), None, data) for name, mime, data in attachments
            ),
        )
        service = IntakeService(
            self.ws.sessions, storage=self.storage, composio=FakeComposioClient()
        )
        return await service.ingest(self.ctx, msg, connection_id=None, account_id=None)

    async def run(self, text: str, *, requirements: bool = False, **kw: Any) -> IntakeOutcome:
        stored = await self.ingest(text, **kw)
        assert stored.message_id is not None
        return await self.graph(requirements=requirements).run(self.ctx, stored.message_id)

    async def analysis(self, message_id: uuid.UUID) -> MessageAnalysis:
        async with tenant_session(self.ctx, self.ws.sessions) as s:
            return (
                await s.execute(
                    select(MessageAnalysis).where(MessageAnalysis.message_id == message_id)
                )
            ).scalar_one()

    async def thread_of(self, message_id: uuid.UUID) -> MessageThread:
        row = await self.analysis(message_id)
        async with tenant_session(self.ctx, self.ws.sessions) as s:
            return (
                await s.execute(select(MessageThread).where(MessageThread.id == row.thread_id))
            ).scalar_one()

    async def approvals(self) -> list[Approval]:
        async with tenant_session(self.ctx, self.ws.sessions) as s:
            return list((await s.execute(select(Approval).order_by(Approval.created_at))).scalars())

    async def commitments(self) -> list[Commitment]:
        async with tenant_session(self.ctx, self.ws.sessions) as s:
            return list((await s.execute(select(Commitment))).scalars())


async def make_env(ws: Workspace, harness: IntakeHarness | None = None) -> Env:
    seeded = await seed_world(WORLD, ctx_of(ws), ws.sessions)
    env = Env(ws, WORLD, seeded, harness or intake_harness())
    await ensure_vector_collections(env.vectors, dense_size=env.embeddings.dimensions)
    return env

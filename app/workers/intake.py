"""`ai_fast` queue: the Smart inbox workflow for one stored message (ADR 0049).

Enqueued by the ingest task after a message is stored. Idempotent: the workflow skips a message
that already has an analysis, so at-least-once delivery is safe. A `deferred` run (providers
down, budget) is retried with the router's `retry_after_s`.
"""

from __future__ import annotations

import uuid
from contextlib import AbstractAsyncContextManager
from datetime import timedelta

from app.ai.readers.intake import (
    IntakeClassifyReader,
    RequirementExtractReader,
    TranslationReader,
)
from app.ai.router.factory import build_model_router
from app.ai.router.router import ModelRouter
from app.clients.embeddings.factory import get_embeddings
from app.clients.queue.factory import get_task_queue
from app.clients.scanning.factory import get_virus_scanner
from app.clients.storage.factory import get_storage
from app.clients.vectors.factory import get_vector_store
from app.core import tenancy
from app.core.config import get_settings
from app.core.intake_constants import INTAKE_TASK
from app.core.logging import get_logger
from app.core.tenancy import TenantContext
from app.db.session import SessionFactory, SessionMaker
from app.db.vectors import VectorRepository
from app.repositories.ai_run import AIRunRepositories, ai_run_repositories
from app.repositories.document import DocumentRepositories
from app.repositories.shipment import ShipmentRepositories
from app.services.ai_feature_service import AIFeatureGate
from app.services.ai_run_service import AIRunService
from app.services.document_service import DocumentService, DocumentSettings
from app.services.intake_graph import IntakeGraph, IntakeOutcome, IntakeSettings
from app.services.intake_timers import default_approval_settings
from app.services.product_index_service import ProductIndexService
from app.services.requirement_analysis_service import RequirementAnalysisService
from app.services.shipments.coordinator import ShipmentCoordinator
from app.services.shipments.signals import TrackSignals
from app.workers.base import TenantTask
from app.workers.celery_app import celery_app
from app.workers.runner import run_async

log = get_logger("worker.intake")

MAX_DEFERRALS = 5


def _router(sessions: SessionMaker) -> ModelRouter:
    def scope(ctx: TenantContext) -> AbstractAsyncContextManager[AIRunRepositories]:
        return ai_run_repositories(ctx, sessions)

    return build_model_router(AIRunService(scope))


def build_intake_graph(sessions: SessionMaker = SessionFactory) -> IntakeGraph:
    settings = get_settings()
    router = _router(sessions)
    storage = get_storage()
    queue = get_task_queue()

    def documents(ctx: TenantContext, repos: DocumentRepositories) -> DocumentService:
        return DocumentService(
            ctx,
            repos,
            storage,
            get_virus_scanner(),
            queue,
            DocumentSettings(
                max_bytes=settings.document_max_bytes,
                signed_url_ttl=timedelta(seconds=settings.document_signed_url_ttl_s),
                api_prefix=settings.api_v1_prefix,
            ),
            # A file filed under a shipment can move its documents track (ADR 0072).
            shipment_facts=TrackSignals(
                ShipmentCoordinator(ctx, ShipmentRepositories.from_session(repos.documents.db))
            ),
        )

    approvals = default_approval_settings()
    return IntakeGraph(
        sessions,
        storage=storage,
        translator=TranslationReader(router),
        classifier=IntakeClassifyReader(router),
        documents=documents,
        requirements=RequirementAnalysisService(
            sessions,
            storage=storage,
            reader=RequirementExtractReader(router),
            products=ProductIndexService(VectorRepository(get_vector_store()), get_embeddings()),
            approvals=approvals,
        ),
        settings=IntakeSettings(approvals=approvals),
        features=AIFeatureGate.on(sessions),
        queue=queue,
    )


async def run_intake_body(graph: IntakeGraph, message_id: str) -> IntakeOutcome:
    return await graph.run(tenancy.current(), uuid.UUID(message_id))


@celery_app.task(base=TenantTask, bind=True, name=INTAKE_TASK, max_retries=MAX_DEFERRALS)
def run_intake(self, message_id: str) -> dict[str, object]:  # type: ignore[no-untyped-def]
    outcome = run_async(run_intake_body(build_intake_graph(), message_id))
    if outcome.status is not None and outcome.status.value == "deferred":
        countdown = int(outcome.retry_after_s or 60)
        log.info("intake_deferred", message_id=message_id, retry_in_s=countdown)
        raise self.retry(countdown=countdown)
    return {
        "status": outcome.status.value if outcome.status else "skipped",
        "skipped": outcome.skipped,
        "held": outcome.held,
    }

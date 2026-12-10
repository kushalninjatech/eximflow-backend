"""Document reading and Document check in the workers (ADRs 0046, 0047).

- `eximflow.extraction.run` (`ai_heavy`): drives one ExtractionGraph run. A run the router
  deferred (providers down, budget) is retried with backoff; a task redelivered after a crash
  resumes from the run's last checkpoint.
- `eximflow.checks.run_shipment` (`ai_fast`): the CheckGraph for one shipment, triggered when a
  document's fields were written.
"""

from __future__ import annotations

import uuid
from contextlib import AbstractAsyncContextManager
from datetime import timedelta

from app.ai.graphs.extraction import ExtractionSettings
from app.ai.readers.documents import NameEquivalenceReader
from app.ai.router.factory import build_model_router
from app.ai.router.router import ModelRouter
from app.clients.ocr.factory import get_ocr
from app.clients.queue.base import TaskQueue
from app.clients.queue.factory import get_task_queue
from app.clients.storage.factory import get_storage
from app.core import tenancy
from app.core.ai_features import PAUSE_REASONS, AIFeature, AIMode, FeatureReason
from app.core.config import get_settings
from app.core.exceptions import ConflictError, NotFoundError
from app.core.extraction_constants import ExtractionStatus, ExtractionTrigger
from app.core.logging import get_logger
from app.core.rules_constants import CheckRunTrigger
from app.core.tenancy import TenantContext
from app.db.session import SessionFactory, SessionMaker, tenant_session
from app.repositories.ai_run import AIRunRepositories, ai_run_repositories
from app.repositories.document import DocumentRepositories
from app.repositories.extraction import ExtractionRepositories, workflow_scope
from app.services.ai_feature_service import AIFeatureGate
from app.services.ai_run_service import AIRunService
from app.services.approval_service import ApprovalSettings
from app.services.check_workflow_service import CheckWorkflowService
from app.services.extraction_service import (
    CHECK_TASK,
    EXTRACTION_TASK,
    ExtractionRunner,
    ExtractionService,
    readers_for,
)
from app.workers.base import TenantTask
from app.workers.celery_app import celery_app
from app.workers.runner import run_async

log = get_logger("worker.extraction")


AI_OFF_REASON = "ai_feature_disabled"
# Off reasons a skipped run records by name (the rest record `AI_OFF_REASON`).
_NAMED_SKIP_REASONS = PAUSE_REASONS | {FeatureReason.PLATFORM_OVERRIDE}


class ExtractionDeferredError(Exception):
    """The model router deferred the run; Celery retries it with backoff."""


def session_factory() -> SessionMaker:
    """Overridden in tests."""
    return SessionFactory


def build_router(sessions: SessionMaker) -> ModelRouter:
    def scope(ctx: TenantContext) -> AbstractAsyncContextManager[AIRunRepositories]:
        return ai_run_repositories(ctx, sessions)

    return build_model_router(AIRunService(scope))


def build_runner(sessions: SessionMaker) -> ExtractionRunner:
    settings = get_settings()
    return ExtractionRunner(
        workflow_scope(sessions),
        get_storage(),
        get_task_queue(),
        readers_for(build_router(sessions)),
        ocr=get_ocr(),
        settings=ExtractionSettings(
            ocr_languages=settings.ocr_languages,
            min_type_confidence=settings.extraction_min_type_confidence,
            second_opinion=settings.extraction_second_opinion,
        ),
    )


def build_check_workflow(sessions: SessionMaker) -> CheckWorkflowService:
    settings = get_settings()
    return CheckWorkflowService(
        workflow_scope(sessions),
        NameEquivalenceReader(build_router(sessions)),
        approvals=ApprovalSettings(
            undo_window=timedelta(seconds=settings.outbox_undo_window_s),
            raise_after=settings.approvals_raise_after,
            app_link_domains=frozenset(d.lower() for d in settings.app_link_domains),
        ),
    )


async def queue_after_render(
    ctx: TenantContext,
    document_id: uuid.UUID,
    sessions: SessionMaker,
    queue: TaskQueue | None = None,
) -> uuid.UUID | None:
    """After pages are rendered: queue the document's first AI reading (not for documents we
    generated). Returns the run id, or None when the document isn't for reading or Document
    reading is turned off (ADR 0080: the document stays stored and shown). In shadow mode the
    reading is queued as a shadow reading (ADR 0212): its fields go only to a shadow run."""
    mode = await AIFeatureGate.on(sessions).mode(ctx, AIFeature.DOCUMENT_READING)
    if mode is AIMode.OFF:
        log.info("extraction_not_queued", document_id=str(document_id), reason="ai_off")
        return None
    trigger = ExtractionTrigger.SHADOW if mode is AIMode.SHADOW else ExtractionTrigger.RENDERED
    async with tenant_session(ctx, sessions) as session:
        service = ExtractionService(
            ctx,
            DocumentRepositories.for_session(session),
            ExtractionRepositories.for_session(session),
            queue or get_task_queue(),
        )
        try:
            run = await service.request(document_id, trigger=trigger)
        except (ConflictError, NotFoundError) as exc:
            log.info("extraction_not_queued", document_id=str(document_id), reason=str(exc))
            return None
        return run.id


async def run_extraction(ctx: TenantContext, run_id: uuid.UUID) -> ExtractionStatus:
    sessions = session_factory()
    runner = build_runner(sessions)
    decision = await AIFeatureGate.on(sessions).decision(ctx, AIFeature.DOCUMENT_READING)
    if decision.mode is AIMode.OFF:
        # Turned off (or paused by a used-up allowance, ADR 0214, or by AI credits, #709, or
        # turned off by EximFlow, #716) after the run was queued: close it without a model call.
        # In shadow (ADR 0212) the runner decides by the run.
        reason = decision.reason.value if decision.reason in _NAMED_SKIP_REASONS else AI_OFF_REASON
        await runner.skip(ctx, run_id, reason=reason)
        return ExtractionStatus.SKIPPED
    return await runner.run(ctx, run_id, mode=decision.mode)


@celery_app.task(
    base=TenantTask,
    name=EXTRACTION_TASK,
    autoretry_for=(ExtractionDeferredError,),
    retry_backoff=60,
    retry_backoff_max=1800,
    max_retries=8,
)
def extract_document(run_id: str) -> str:
    status = run_async(run_extraction(tenancy.current(), uuid.UUID(run_id)))
    if status is ExtractionStatus.DEFERRED:
        raise ExtractionDeferredError(run_id)
    return status.value


async def run_check(ctx: TenantContext, shipment_id: uuid.UUID) -> int:
    sessions = session_factory()
    # Document check's AI review off (ADR 0080): the deterministic checks still run and update
    # the shipment's risk; no AI analysis and no correction drafts.
    ai = await AIFeatureGate.on(sessions).enabled(ctx, AIFeature.DOCUMENT_CHECK)
    try:
        result = await build_check_workflow(sessions).run(
            ctx, shipment_id, trigger=CheckRunTrigger.DOCUMENT_RECEIVED, ai=ai
        )
    except NotFoundError:
        return 0
    return result.check_run.blocking_count


@celery_app.task(base=TenantTask, name=CHECK_TASK)
def check_shipment(shipment_id: str, document_id: str | None = None) -> int:
    """Returns the number of blocking findings."""
    return run_async(run_check(tenancy.current(), uuid.UUID(shipment_id)))

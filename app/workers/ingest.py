"""`ingest` queue: normalise, store and screen inbound messages (BUILD_PROMPT §8.1 steps 1-2).

Enqueued by the Composio webhook with the storage key of the verified event. Idempotent: the
message key claim inside `IntakeService` makes a redelivered task a no-op (at-least-once Celery).
"""

from __future__ import annotations

import uuid

from app.clients.composio.base import ComposioUnavailableError
from app.clients.composio.factory import get_composio
from app.clients.queue.base import TaskQueue
from app.clients.queue.factory import get_task_queue
from app.clients.storage.factory import get_storage
from app.core import tenancy
from app.core.ai_features import AIFeature
from app.core.constants import TaskQueueName
from app.core.intake_constants import INTAKE_TASK
from app.core.logging import get_logger
from app.db.session import SessionFactory
from app.services.ai_feature_service import AIFeatureGate
from app.services.intake_service import IngestError, IntakeService
from app.services.webhook_service import INGEST_TASK
from app.workers.base import TenantTask
from app.workers.celery_app import celery_app
from app.workers.runner import run_async

log = get_logger("worker.ingest")


def build_intake_service() -> IntakeService:
    return IntakeService(SessionFactory, storage=get_storage(), composio=get_composio())


async def ingest_message_body(
    service: IntakeService,
    *,
    event_key: str,
    connection_id: str,
    queue: TaskQueue | None = None,
    features: AIFeatureGate | None = None,
) -> dict[str, object]:
    ctx = tenancy.current()
    try:
        outcome = await service.ingest_event(
            ctx, event_key=event_key, connection_id=uuid.UUID(connection_id)
        )
    except IngestError as exc:
        log.warning("ingest_skipped", reason=str(exc))
        return {"status": "skipped"}
    analyse = queue is not None and outcome.message_id is not None
    if analyse and features is not None and not await features.enabled(ctx, AIFeature.SMART_INBOX):
        # Smart inbox is off (ADR 0080): the message is stored and shown, just not analysed.
        log.info("intake_not_queued_ai_off", message_id=str(outcome.message_id))
        analyse = False
    if analyse and queue is not None and outcome.message_id is not None:
        # Hook into the Smart inbox workflow (ADR 0049). Also on a duplicate: if a crash came
        # between the store and this enqueue, the redelivery still starts the analysis; the
        # workflow itself skips messages it has already analysed.
        await queue.enqueue(
            INTAKE_TASK, ctx, {"message_id": str(outcome.message_id)}, queue=TaskQueueName.AI_FAST
        )
    return {
        "status": "duplicate" if outcome.duplicate else "stored",
        "message_id": str(outcome.message_id) if outcome.message_id else None,
        "held": outcome.held,
    }


@celery_app.task(
    base=TenantTask,
    name=INGEST_TASK,
    autoretry_for=(ComposioUnavailableError,),
    retry_backoff=True,
    retry_backoff_max=600,
    max_retries=6,
)
def ingest_message(
    event_key: str,
    connection_id: str,
    provider: str | None = None,
    trigger_slug: str | None = None,
    webhook_event_id: str | None = None,
) -> dict[str, object]:
    return run_async(
        ingest_message_body(
            build_intake_service(),
            event_key=event_key,
            connection_id=connection_id,
            queue=get_task_queue(),
            features=AIFeatureGate.on(SessionFactory),
        )
    )

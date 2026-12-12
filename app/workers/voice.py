"""Voice notes (#127): transcribe a note and read it into suggestions, on the `ai_fast` queue.

Enqueued by the upload API, `POST /voice-notes/{id}/transcribe` and WhatsApp voice notes
(`store_incoming_note`). Idempotent: `VoiceProcessor` skips a note that is already transcribed,
and the meter is keyed by the note. A party's transcript enters the inbox through the intake path
and is then analysed like any message (Smart inbox), unless Smart inbox is off.
"""

from __future__ import annotations

import uuid
from contextlib import AbstractAsyncContextManager
from dataclasses import dataclass

from app.ai.router.factory import build_model_router
from app.clients.composio.factory import get_composio
from app.clients.queue.base import TaskQueue
from app.clients.queue.factory import get_task_queue
from app.clients.storage.factory import get_storage
from app.core import tenancy
from app.core.ai_features import AIFeature, AIMode
from app.core.constants import TaskQueueName
from app.core.intake_constants import INTAKE_TASK
from app.core.tenancy import TenantContext
from app.db.session import SessionMaker
from app.repositories.ai_run import AIRunRepositories, ai_run_repositories
from app.services.ai_feature_service import AIFeatureGate
from app.services.ai_run_service import AIRunService
from app.services.intake.normalize import NormalizedMessage
from app.services.intake_service import IngestOutcome, IntakeService
from app.services.voice_service import TRANSCRIBE_TASK, VoiceProcessor
from app.workers.base import TenantTask
from app.workers.celery_app import celery_app
from app.workers.runner import run_async
from app.workers.tasks import session_factory


@dataclass
class InboxIntake:
    """A party's transcript into the inbox: stored and screened by `IntakeService`, then queued
    for Smart inbox analysis like any inbound message (ADR 0049)."""

    service: IntakeService
    queue: TaskQueue
    features: AIFeatureGate

    async def ingest(
        self,
        ctx: TenantContext,
        msg: NormalizedMessage,
        *,
        connection_id: uuid.UUID | None,
        account_id: str | None,
    ) -> IngestOutcome:
        outcome = await self.service.ingest(
            ctx, msg, connection_id=connection_id, account_id=account_id
        )
        if (
            outcome.message_id is not None
            and await self.features.mode(ctx, AIFeature.SMART_INBOX) is not AIMode.OFF
        ):
            await self.queue.enqueue(
                INTAKE_TASK,
                ctx,
                {"message_id": str(outcome.message_id)},
                queue=TaskQueueName.AI_FAST,
            )
        return outcome


def build_voice_processor(sessions: SessionMaker | None = None) -> VoiceProcessor:
    db = sessions or session_factory()

    def scope(ctx: TenantContext) -> AbstractAsyncContextManager[AIRunRepositories]:
        return ai_run_repositories(ctx, db)

    features = AIFeatureGate.on(db)
    storage = get_storage()
    return VoiceProcessor(
        db,
        build_model_router(AIRunService(scope)),
        storage,
        features,
        intake=InboxIntake(
            IntakeService(db, storage=storage, composio=get_composio()),
            get_task_queue(),
            features,
        ),
    )


@celery_app.task(base=TenantTask, name=TRANSCRIBE_TASK)
def transcribe_voice_note(voice_note_id: str) -> str:
    return run_async(
        build_voice_processor().process(tenancy.current(), uuid.UUID(voice_note_id))
    ).value

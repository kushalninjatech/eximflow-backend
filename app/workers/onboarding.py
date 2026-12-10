"""Onboarding import in the workers (ADR 0724, #682).

- `eximflow.onboarding.read_file` (`ai_heavy`): one uploaded file through the handler for its
  kind; a redelivery of a file already read does nothing.
- `eximflow.onboarding.consolidate` (`ai_fast`): the batch's raw proposals folded for review,
  queued when its last file finishes (and again whenever more files finish).
"""

from __future__ import annotations

import uuid
from contextlib import AbstractAsyncContextManager

from app.ai.router.factory import build_model_router
from app.clients.ocr.factory import get_ocr
from app.clients.queue.factory import get_task_queue
from app.clients.rendering.factory import get_renderer
from app.clients.storage.base import ObjectStorage
from app.clients.storage.factory import get_storage
from app.core import tenancy
from app.core.config import get_settings
from app.core.onboarding_constants import CONSOLIDATE_TASK, READ_FILE_TASK
from app.core.tenancy import TenantContext
from app.db.session import SessionFactory, SessionMaker
from app.repositories.ai_run import AIRunRepositories, ai_run_repositories
from app.services.ai_feature_service import AIFeatureGate
from app.services.ai_run_service import AIRunService
from app.services.onboarding.dispatch import OnboardingDispatcher
from app.services.onboarding.handlers import HandlerDeps
from app.workers.base import TenantTask
from app.workers.celery_app import celery_app
from app.workers.runner import run_async


def session_factory() -> SessionMaker:
    """Overridden in tests."""
    return SessionFactory


def handler_deps(sessions: SessionMaker, storage: ObjectStorage) -> HandlerDeps:
    """What the handlers share, built once per task (as `app.workers.extraction` builds them)."""

    def scope(ctx: TenantContext) -> AbstractAsyncContextManager[AIRunRepositories]:
        return ai_run_repositories(ctx, sessions)

    return HandlerDeps(
        sessions=sessions,
        storage=storage,
        router=build_model_router(AIRunService(scope)),
        renderer=get_renderer(),
        ocr=get_ocr(),
        features=AIFeatureGate.on(sessions),
        settings=get_settings(),
    )


def build_dispatcher(sessions: SessionMaker) -> OnboardingDispatcher:
    storage = get_storage()
    return OnboardingDispatcher(
        sessions, storage, get_task_queue(), deps=lambda: handler_deps(sessions, storage)
    )


@celery_app.task(base=TenantTask, name=READ_FILE_TASK)
def read_file(file_id: str) -> str | None:
    """The status the file ended in; None when it wasn't claimable (already read or taken)."""
    dispatcher = build_dispatcher(session_factory())
    status = run_async(dispatcher.read(tenancy.current(), uuid.UUID(file_id)))
    return status.value if status else None


@celery_app.task(base=TenantTask, name=CONSOLIDATE_TASK)
def consolidate(onboarding_import_id: str) -> dict[str, int]:
    dispatcher = build_dispatcher(session_factory())
    summary = run_async(dispatcher.consolidate(tenancy.current(), uuid.UUID(onboarding_import_id)))
    return summary._asdict()

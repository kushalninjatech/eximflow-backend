"""Document background work: render pages once per file (ADR 0029). Runs on the `ingest` queue."""

from __future__ import annotations

import uuid

from app.clients.rendering.base import DocumentRenderer, RenderLimits
from app.clients.rendering.factory import get_renderer
from app.clients.storage.base import ObjectStorage
from app.clients.storage.factory import get_storage
from app.core import tenancy
from app.core.config import Settings, get_settings
from app.core.tenancy import TenantContext
from app.db.session import SessionFactory, SessionMaker
from app.repositories.document import document_scope
from app.services.document_render_service import DocumentRenderService, RenderOutcome
from app.services.document_service import RENDER_TASK
from app.workers.base import TenantTask
from app.workers.celery_app import celery_app
from app.workers.runner import run_async


def build_render_service(
    sessions: SessionMaker, storage: ObjectStorage, renderer: DocumentRenderer, settings: Settings
) -> DocumentRenderService:
    return DocumentRenderService(
        document_scope(sessions),
        storage,
        renderer,
        RenderLimits(
            dpi=settings.document_render_dpi,
            max_px=settings.document_render_max_px,
            max_pages=settings.document_max_pages,
        ),
        wait_s=settings.document_render_wait_s,
    )


async def render(ctx: TenantContext, document_id: uuid.UUID) -> RenderOutcome:
    service = build_render_service(SessionFactory, get_storage(), get_renderer(), get_settings())
    return await service.render(ctx, document_id)


async def queue_reading(ctx: TenantContext, document_id: uuid.UUID) -> None:
    from app.workers.extraction import queue_after_render

    await queue_after_render(ctx, document_id, SessionFactory)


async def render_and_queue_reading(ctx: TenantContext, document_id: uuid.UUID) -> RenderOutcome:
    """Render, then queue the first AI reading of the pages (ADR 0046)."""
    outcome = await render(ctx, document_id)
    if outcome in (RenderOutcome.RENDERED, RenderOutcome.COPIED):
        await queue_reading(ctx, document_id)
    return outcome


@celery_app.task(base=TenantTask, name=RENDER_TASK)
def render_document(document_id: str) -> str:
    """Rasterise a document's pages and read its text layer, then queue its AI reading. Safe to
    run more than once."""
    return run_async(render_and_queue_reading(tenancy.current(), uuid.UUID(document_id))).value

"""The render task runs inside its tenant context and reports the outcome."""

from __future__ import annotations

import uuid

import pytest

from app.core.config import get_settings
from app.core.tenancy import TenantContext
from app.services.document_render_service import RenderOutcome
from app.workers import documents
from app.workers.base import TENANT_KWARG


def test_render_task_runs_with_the_tenant(
    monkeypatch: pytest.MonkeyPatch, tenant_a: TenantContext
) -> None:
    seen: list[tuple[TenantContext, uuid.UUID]] = []

    async def fake_render(ctx: TenantContext, document_id: uuid.UUID) -> RenderOutcome:
        seen.append((ctx, document_id))
        return RenderOutcome.RENDERED

    queued: list[uuid.UUID] = []

    async def fake_queue(ctx: TenantContext, document_id: uuid.UUID) -> None:
        queued.append(document_id)

    monkeypatch.setattr(documents, "render", fake_render)
    monkeypatch.setattr(documents, "queue_reading", fake_queue)
    doc_id = uuid.uuid4()
    result = documents.render_document(
        document_id=str(doc_id), **{TENANT_KWARG: tenant_a.model_dump(mode="json")}
    )
    assert result == "rendered"
    assert seen == [(tenant_a, doc_id)]
    assert queued == [doc_id]  # the pages go on to AI reading (ADR 0046)


def test_a_failed_render_queues_no_reading(
    monkeypatch: pytest.MonkeyPatch, tenant_a: TenantContext
) -> None:
    async def fake_render(ctx: TenantContext, document_id: uuid.UUID) -> RenderOutcome:
        return RenderOutcome.FAILED

    async def fake_queue(ctx: TenantContext, document_id: uuid.UUID) -> None:
        raise AssertionError("must not queue")

    monkeypatch.setattr(documents, "render", fake_render)
    monkeypatch.setattr(documents, "queue_reading", fake_queue)
    result = documents.render_document(
        document_id=str(uuid.uuid4()), **{TENANT_KWARG: tenant_a.model_dump(mode="json")}
    )
    assert result == "failed"


def test_render_task_is_registered_on_the_ingest_route() -> None:
    from app.workers.celery_app import celery_app

    assert "eximflow.documents.render" in celery_app.tasks


def test_build_render_service_uses_settings() -> None:
    from app.clients.rendering.fake import FakeRenderer
    from app.clients.storage.fake import FakeStorage
    from app.db.session import SessionFactory

    service = documents.build_render_service(
        SessionFactory, FakeStorage(), FakeRenderer(), get_settings()
    )
    assert service._limits.dpi == get_settings().document_render_dpi

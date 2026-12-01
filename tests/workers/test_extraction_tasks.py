"""Extraction and check tasks: tenant context, deferral retries, registration and wiring."""

from __future__ import annotations

import uuid

import pytest

from app.core.extraction_constants import ExtractionStatus
from app.core.tenancy import TenantContext
from app.services.extraction_service import CHECK_TASK, EXTRACTION_TASK, ExtractionRunner
from app.workers import extraction
from app.workers.base import TENANT_KWARG


def test_tasks_are_registered() -> None:
    from app.workers.celery_app import celery_app

    assert EXTRACTION_TASK in celery_app.tasks
    assert CHECK_TASK in celery_app.tasks


def test_extract_task_runs_with_the_tenant(
    monkeypatch: pytest.MonkeyPatch, tenant_a: TenantContext
) -> None:
    seen: list[tuple[TenantContext, uuid.UUID]] = []

    async def fake(ctx: TenantContext, run_id: uuid.UUID) -> ExtractionStatus:
        seen.append((ctx, run_id))
        return ExtractionStatus.SUCCEEDED

    monkeypatch.setattr(extraction, "run_extraction", fake)
    run_id = uuid.uuid4()
    result = extraction.extract_document(
        run_id=str(run_id), **{TENANT_KWARG: tenant_a.model_dump(mode="json")}
    )
    assert result == "succeeded"
    assert seen == [(tenant_a, run_id)]


def test_a_deferred_run_raises_for_a_retry(
    monkeypatch: pytest.MonkeyPatch, tenant_a: TenantContext
) -> None:
    async def fake(ctx: TenantContext, run_id: uuid.UUID) -> ExtractionStatus:
        return ExtractionStatus.DEFERRED

    monkeypatch.setattr(extraction, "run_extraction", fake)
    task = extraction.extract_document
    assert extraction.ExtractionDeferredError in task.autoretry_for
    with pytest.raises(extraction.ExtractionDeferredError):
        task(run_id=str(uuid.uuid4()), **{TENANT_KWARG: tenant_a.model_dump(mode="json")})


def test_check_task_runs_with_the_tenant(
    monkeypatch: pytest.MonkeyPatch, tenant_a: TenantContext
) -> None:
    seen: list[uuid.UUID] = []

    async def fake(ctx: TenantContext, shipment_id: uuid.UUID) -> int:
        seen.append(shipment_id)
        return 2

    monkeypatch.setattr(extraction, "run_check", fake)
    sid = uuid.uuid4()
    result = extraction.check_shipment(
        shipment_id=str(sid), document_id=None, **{TENANT_KWARG: tenant_a.model_dump(mode="json")}
    )
    assert result == 2
    assert seen == [sid]


def test_builders_assemble_the_runner_and_the_check_workflow() -> None:
    from app.db.session import SessionFactory

    runner = extraction.build_runner(SessionFactory)
    assert isinstance(runner, ExtractionRunner)
    service = extraction.build_check_workflow(SessionFactory)
    assert service._approvals.undo_window.total_seconds() > 0

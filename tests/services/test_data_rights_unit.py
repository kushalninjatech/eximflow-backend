"""Data-rights pieces that need no database (ADR 0068)."""

from __future__ import annotations

import uuid
from datetime import UTC, date, datetime
from decimal import Decimal
from enum import StrEnum

import pytest

from app.clients.queue.fake import FakeTaskQueue
from app.core.constants import ActorType
from app.core.data_rights_constants import (
    DATA_RIGHTS_TASK,
    TIMER_PHASES,
    DataRightsPhase,
    DataRightsTimer,
)
from app.core.tenancy import TenantContext
from app.packs.base import TRADE_RECORD_TYPES, RecordRetention
from app.packs.registry import get_pack, record_retention
from app.repositories.data_rights import jsonable, tenant_tables
from app.services import timer_handlers
from app.services.data_rights_service import _safe_filename
from app.services.timer_handlers import TimerJob, default_registry


def test_retention_dates_add_whole_years() -> None:
    rule = RecordRetention(years=8, document_types=frozenset({"CI"}), basis="x")
    assert rule.retain_until("CI", date(2026, 3, 31)) == date(2034, 3, 31)
    seven = RecordRetention(years=7, document_types=frozenset({"CI"}), basis="x")
    assert seven.retain_until("CI", date(2028, 2, 29)) == date(2035, 2, 28)
    assert rule.retain_until("MSDS", date(2026, 1, 1)) is None
    assert (
        RecordRetention(0, frozenset({"CI"}), "none").retain_until("CI", date(2026, 1, 1)) is None
    )


@pytest.mark.parametrize("years", [-1, 31])
def test_retention_years_are_bounded(years: int) -> None:
    with pytest.raises(ValueError, match="0-30"):
        RecordRetention(years=years, document_types=frozenset(), basis="x")


def test_country_rules_fall_back_to_global() -> None:
    assert record_retention("IN").years == 8
    assert record_retention("ZZ").years == record_retention(None).years == 7
    assert record_retention("US") is (get_pack("US").record_retention or record_retention(None))
    assert {"CI", "CUSTOMS_DEC", "BL"} <= TRADE_RECORD_TYPES
    assert "MSDS" not in TRADE_RECORD_TYPES


class Colour(StrEnum):
    RED = "red"


@pytest.mark.parametrize(
    ("value", "expected"),
    [
        (None, None),
        (uuid.UUID(int=1), "00000000-0000-0000-0000-000000000001"),
        (Decimal("12.5000"), "12.5000"),
        (datetime(2026, 1, 2, 3, 4, tzinfo=UTC), "2026-01-02T03:04:00+00:00"),
        (date(2026, 1, 2), "2026-01-02"),
        (Colour.RED, "red"),
        (b"\x00\x01", "AAE="),
        ({"a": [uuid.UUID(int=0)]}, {"a": ["00000000-0000-0000-0000-000000000000"]}),
        ((1, 2), [1, 2]),
        (object, str(object)),
    ],
)
def test_jsonable(value: object, expected: object) -> None:
    assert jsonable(value) == expected


@pytest.mark.parametrize(
    ("name", "safe"),
    [("invoice 1.pdf", "invoice_1.pdf"), ("../../etc/passwd", "etc_passwd"), ("", "file")],
)
def test_archive_file_names_are_safe(name: str, safe: str) -> None:
    assert _safe_filename(name) == safe


def test_tables_are_discovered_parents_first() -> None:
    names = [t.name for t in tenant_tables()]
    assert "tenant_data_requests" in names
    assert names.index("documents") < names.index("document_fields")
    assert "tenants" not in names  # global


def test_every_data_rights_timer_has_a_handler_and_a_phase() -> None:
    registry = default_registry()
    for kind in DataRightsTimer:
        assert registry.get(kind.value) is not None
        assert TIMER_PHASES[kind.value] in DataRightsPhase


async def test_the_timer_handler_enqueues_the_task(monkeypatch: pytest.MonkeyPatch) -> None:
    queue = FakeTaskQueue()
    monkeypatch.setattr("app.clients.queue.factory.get_task_queue", lambda: queue)
    ctx = TenantContext(tenant_id=uuid.uuid4(), actor_type=ActorType.SYSTEM)
    subject = uuid.uuid4()
    job = TimerJob(
        id=uuid.uuid4(),
        kind=DataRightsTimer.PURGE.value,
        subject_type="tenant_data_request",
        subject_id=subject,
        due_at=datetime(2026, 1, 1, tzinfo=UTC),
    )
    await timer_handlers.handle_data_rights(ctx, None, job)  # type: ignore[arg-type]
    [task] = queue.enqueued
    assert task.task == DATA_RIGHTS_TASK
    assert task.payload == {"request_id": str(subject), "phase": "purge"}


def test_the_worker_task_is_registered() -> None:
    from app.workers import tasks  # noqa: F401 - registers every task
    from app.workers.celery_app import celery_app

    assert DATA_RIGHTS_TASK in celery_app.tasks

"""OpenTelemetry metrics (ADR 0066): instrument names, attributes and the ops collector."""

from __future__ import annotations

import uuid
from collections.abc import AsyncIterator, Iterator, Sequence
from contextlib import asynccontextmanager
from datetime import UTC, datetime
from decimal import Decimal
from typing import Any

import pytest
from opentelemetry import metrics as otel_metrics
from opentelemetry.sdk.metrics import MeterProvider
from opentelemetry.sdk.metrics.export import InMemoryMetricReader

from app.core import metrics
from app.services.ops_metrics_service import TIMER_LAG_ALERT_S, OpsMetricsService


@pytest.fixture
def reader() -> Iterator[InMemoryMetricReader]:
    memory = InMemoryMetricReader()
    metrics.use_meter_provider(MeterProvider(metric_readers=[memory]))
    yield memory
    metrics.use_meter_provider(otel_metrics.get_meter_provider())


def _points(reader: InMemoryMetricReader) -> dict[str, list[Any]]:
    data = reader.get_metrics_data()
    out: dict[str, list[Any]] = {}
    assert data is not None
    for rm in data.resource_metrics:
        for sm in rm.scope_metrics:
            for metric in sm.metrics:
                out.setdefault(metric.name, []).extend(metric.data.data_points)
    return out


def test_ai_cost_is_counted_per_tenant(reader: InMemoryMetricReader) -> None:
    tenant = uuid.uuid4()
    metrics.record_ai_cost(tenant, Decimal("0.25"), task="document_fields")
    metrics.record_ai_cost(tenant, Decimal("0.50"), task="document_fields")
    metrics.record_ai_cost(tenant, Decimal("0"), task="ignored")
    [point] = _points(reader)["eximflow.ai.cost"]
    assert point.value == pytest.approx(0.75)
    assert dict(point.attributes) == {"tenant_id": str(tenant), "task": "document_fields"}


def test_latency_histograms(reader: InMemoryMetricReader) -> None:
    metrics.record_approval_latency(42.0, action_type="send_message", outcome="approved")
    metrics.record_timer_dispatch_lag(-3.0, kind="cutoff_reminder")
    points = _points(reader)
    [approval] = points["eximflow.approvals.latency"]
    assert approval.sum == 42.0
    assert dict(approval.attributes) == {"action_type": "send_message", "outcome": "approved"}
    [timer] = points["eximflow.timers.dispatch_lag"]
    assert timer.sum == 0.0  # early timers count as on time


def test_gauges(reader: InMemoryMetricReader) -> None:
    metrics.set_queue_depth("ai_heavy", 7)
    metrics.set_outbox_items("failed", 2)
    metrics.set_timer_lag(-1)
    points = _points(reader)
    assert [(dict(p.attributes), p.value) for p in points["eximflow.celery.queue_depth"]] == [
        ({"queue": "ai_heavy"}, 7)
    ]
    assert points["eximflow.outbox.items"][0].value == 2
    assert points["eximflow.timers.lag"][0].value == 0


class FakeCounts:
    def __init__(self, outbox: dict[str, int], lag: float) -> None:
        self.outbox, self.lag = outbox, lag

    async def outbox_status_counts(self) -> dict[str, int]:
        return self.outbox

    async def timer_lag_seconds(self, now: datetime) -> float:
        return self.lag


class FakeDepths:
    async def depths(self, queues: Sequence[str]) -> dict[str, int]:
        return {q: n for n, q in enumerate(queues)}


@pytest.mark.parametrize(("lag", "alert"), [(10.0, False), (TIMER_LAG_ALERT_S + 1, True)])
async def test_ops_collector_sets_every_gauge(
    reader: InMemoryMetricReader, lag: float, alert: bool
) -> None:
    @asynccontextmanager
    async def counts() -> AsyncIterator[FakeCounts]:
        yield FakeCounts({"pending": 3, "failed": 1}, lag)

    service = OpsMetricsService(counts, FakeDepths(), ["default", "ai_heavy"])
    snapshot = await service.collect(datetime(2026, 12, 1, tzinfo=UTC))
    assert snapshot.queue_depth == {"default": 0, "ai_heavy": 1}
    assert snapshot.timer_lag_alert is alert
    points = _points(reader)
    outbox = {p.attributes["status"]: p.value for p in points["eximflow.outbox.items"]}
    assert outbox["pending"] == 3
    assert outbox["sent"] == 0  # statuses without items report zero, not nothing
    assert points["eximflow.timers.lag"][0].value == lag


def test_configure_metrics_is_idempotent(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(metrics, "_configured", True)
    metrics.configure_metrics("api")  # no second provider

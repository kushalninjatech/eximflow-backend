"""OpenTelemetry metrics (BUILD_PROMPT §14, ADR 0066). Exported over OTLP/HTTP when an endpoint is
configured, like traces; otherwise recorded in-process only.

Names (all carry `eximflow.cell_id` on the resource):
- `http.server.request.duration` / `http.server.duration` — from the FastAPI instrumentation
- `eximflow.celery.queue_depth` {queue} — messages waiting per Celery queue
- `eximflow.outbox.items` {status} — outbox items per status (pending, sending, failed, ...)
- `eximflow.timers.lag` — seconds the oldest due, unfired timer is late
- `eximflow.timers.dispatch_lag` {kind} — histogram, seconds between due and fired
- `eximflow.ai.cost` {tenant_id, task} — counter, USD; per tenant per day = increase over 1d
- `eximflow.approvals.latency` {action_type, outcome} — histogram, seconds proposal -> decision

Callers use the `record_*` / `set_*` functions; nothing outside this module touches the SDK.
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from decimal import Decimal

from opentelemetry import metrics
from opentelemetry.metrics import Counter, Histogram, Meter, MeterProvider, _Gauge

from app.core.config import get_settings

METER_NAME = "eximflow"
_LATENCY_BUCKETS = (1, 5, 15, 30, 60, 120, 300, 900, 1800, 3600, 4 * 3600, 24 * 3600)


@dataclass(frozen=True)
class _Instruments:
    queue_depth: _Gauge
    outbox_items: _Gauge
    timer_lag: _Gauge
    timer_dispatch_lag: Histogram
    ai_cost: Counter
    ai_escalations: Counter
    approval_latency: Histogram


def _build(meter: Meter) -> _Instruments:
    return _Instruments(
        queue_depth=meter.create_gauge(
            "eximflow.celery.queue_depth", unit="{message}", description="Messages per queue"
        ),
        outbox_items=meter.create_gauge(
            "eximflow.outbox.items", unit="{item}", description="Outbox items per status"
        ),
        timer_lag=meter.create_gauge(
            "eximflow.timers.lag", unit="s", description="Lateness of the oldest due timer"
        ),
        timer_dispatch_lag=meter.create_histogram(
            "eximflow.timers.dispatch_lag",
            unit="s",
            description="Seconds between a timer's due time and its handler running",
            explicit_bucket_boundaries_advisory=list(_LATENCY_BUCKETS),
        ),
        ai_cost=meter.create_counter(
            "eximflow.ai.cost", unit="USD", description="Model spend per tenant"
        ),
        ai_escalations=meter.create_counter(
            "eximflow.ai.escalations",
            unit="{run}",
            description="Low-cost AI runs retried once on the frontier tier",
        ),
        approval_latency=meter.create_histogram(
            "eximflow.approvals.latency",
            unit="s",
            description="Seconds from proposal to decision",
            explicit_bucket_boundaries_advisory=list(_LATENCY_BUCKETS),
        ),
    )


_instruments = _build(metrics.get_meter(METER_NAME))
_configured = False


def configure_metrics(process: str) -> None:
    """Install the global meter provider once per process (api, worker, beat)."""
    global _configured
    if _configured:
        return
    from opentelemetry.sdk.metrics import MeterProvider as SdkMeterProvider
    from opentelemetry.sdk.metrics.export import MetricReader, PeriodicExportingMetricReader
    from opentelemetry.sdk.resources import Resource

    settings = get_settings()
    resource = Resource.create(
        {
            "service.name": f"{settings.otel_service_name}-{process}",
            "service.version": settings.app_version,
            "deployment.environment": settings.app_env.value,
            "eximflow.cell_id": settings.cell_id,
            "cloud.region": settings.region,
        }
    )
    readers: list[MetricReader] = []
    if settings.otel_exporter_otlp_endpoint:
        from opentelemetry.exporter.otlp.proto.http.metric_exporter import OTLPMetricExporter

        endpoint = f"{settings.otel_exporter_otlp_endpoint.rstrip('/')}/v1/metrics"
        readers.append(PeriodicExportingMetricReader(OTLPMetricExporter(endpoint=endpoint)))
    metrics.set_meter_provider(SdkMeterProvider(resource=resource, metric_readers=readers))
    use_meter_provider(metrics.get_meter_provider())
    _configured = True


def use_meter_provider(provider: MeterProvider) -> None:
    """Re-create the instruments on `provider` (tests use an in-memory reader)."""
    global _instruments
    _instruments = _build(provider.get_meter(METER_NAME))


# ---------------------------------------------------------------- recording


def set_queue_depth(queue: str, depth: int) -> None:
    _instruments.queue_depth.set(depth, {"queue": queue})


def set_outbox_items(status: str, items: int) -> None:
    _instruments.outbox_items.set(items, {"status": status})


def set_timer_lag(seconds: float) -> None:
    _instruments.timer_lag.set(max(0.0, seconds))


def record_timer_dispatch_lag(seconds: float, *, kind: str) -> None:
    _instruments.timer_dispatch_lag.record(max(0.0, seconds), {"kind": kind})


def record_ai_cost(tenant_id: uuid.UUID, usd: Decimal, *, task: str) -> None:
    if usd > 0:
        _instruments.ai_cost.add(float(usd), {"tenant_id": str(tenant_id), "task": task})


def record_ai_escalation(*, task: str, reason: str) -> None:
    _instruments.ai_escalations.add(1, {"task": task, "reason": reason})


def record_approval_latency(seconds: float, *, action_type: str, outcome: str) -> None:
    _instruments.approval_latency.record(
        max(0.0, seconds), {"action_type": action_type, "outcome": outcome}
    )

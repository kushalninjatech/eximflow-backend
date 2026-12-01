"""OpenTelemetry tracing. Exports over OTLP/HTTP only when an endpoint is configured."""

from __future__ import annotations

from opentelemetry import trace
from opentelemetry.sdk.resources import Resource
from opentelemetry.sdk.trace import TracerProvider
from opentelemetry.sdk.trace.export import BatchSpanProcessor

from app.core.config import get_settings

_configured = False


def configure_tracing(process: str) -> None:
    global _configured
    if _configured:
        return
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
    provider = TracerProvider(resource=resource)
    if settings.otel_exporter_otlp_endpoint:
        from opentelemetry.exporter.otlp.proto.http.trace_exporter import OTLPSpanExporter

        endpoint = f"{settings.otel_exporter_otlp_endpoint.rstrip('/')}/v1/traces"
        provider.add_span_processor(BatchSpanProcessor(OTLPSpanExporter(endpoint=endpoint)))
    trace.set_tracer_provider(provider)
    _configured = True

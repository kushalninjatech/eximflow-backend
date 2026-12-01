"""Langfuse tracer (langfuse Python SDK 5.2.0, OpenTelemetry-based; self-hosted server).

Verified 2026-12-01 against the installed SDK (`langfuse/_client/client.py`) and
https://langfuse.com/docs/observability/sdk/instrumentation:
- `Langfuse(public_key=, secret_key=, base_url=)`; `Langfuse.create_trace_id(seed=...)` gives a
  deterministic 32-hex trace id, so `ai_runs.trace_id` links straight to the Langfuse trace.
- `start_observation(trace_context={"trace_id": ...}, name=, as_type="generation", model=,
  input=, output=, metadata=, usage_details=, cost_details=, level=, status_message=)` then `.end()`.
- Spans are exported in background batches; `shutdown()` flushes.
"""

from __future__ import annotations

import uuid

from langfuse import Langfuse

from app.clients.llmtrace.base import GenerationEvent


class LangfuseTracer:
    def __init__(self, client: Langfuse, *, capture_content: bool = False) -> None:
        self._client = client
        self._capture_content = capture_content

    def trace_id_for(self, run_id: uuid.UUID) -> str:
        return Langfuse.create_trace_id(seed=str(run_id))

    def record_generation(self, event: GenerationEvent) -> None:
        usage = event.usage
        observation = self._client.start_observation(
            trace_context={"trace_id": event.trace_id},
            name=event.name,
            as_type="generation",
            model=event.model,
            input=event.input if self._capture_content else None,
            output=event.output if self._capture_content else None,
            metadata={
                **event.metadata,
                "provider": event.provider,
                "status": event.status,
                "run_id": str(event.run_id),
                "prompt_id": event.prompt_id or "",
                "prompt_version": event.prompt_version or "",
                "latency_ms": str(event.latency_ms),
            },
            usage_details={
                "input": usage.input_tokens,
                "input_cached": usage.cached_input_tokens,
                "input_cache_write": usage.cache_write_tokens,
                "output": usage.output_tokens,
            },
            cost_details={"total": float(event.cost_usd)},
            level="ERROR" if event.error else "DEFAULT",
            status_message=event.error,
        )
        observation.end()

    async def close(self) -> None:
        self._client.shutdown()

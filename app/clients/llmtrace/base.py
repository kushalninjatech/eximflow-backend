"""LLM tracing hook (BUILD_PROMPT §7, §14). Vendor-free.

The router reports one generation per provider call. Tracing is best-effort: a tracer must never
block or fail an AI call. Prompt and response bodies are only passed when the deployment allows
content capture (they may contain customer data).
"""

from __future__ import annotations

import uuid
from collections.abc import Mapping
from dataclasses import dataclass, field
from decimal import Decimal
from typing import Protocol

from app.clients.llm.base import LLMUsage


@dataclass(frozen=True, slots=True)
class GenerationEvent:
    trace_id: str
    run_id: uuid.UUID
    name: str
    model: str
    provider: str
    status: str
    usage: LLMUsage
    cost_usd: Decimal
    latency_ms: int
    prompt_id: str | None = None
    prompt_version: str | None = None
    metadata: Mapping[str, str] = field(default_factory=dict)
    input: object | None = None
    output: object | None = None
    error: str | None = None


class LLMTracer(Protocol):
    def trace_id_for(self, run_id: uuid.UUID) -> str: ...

    def record_generation(self, event: GenerationEvent) -> None: ...

    async def close(self) -> None: ...


class NoopTracer:
    """Default: no external tracing; the trace id is the run id (W3C 32-hex format)."""

    def trace_id_for(self, run_id: uuid.UUID) -> str:
        return run_id.hex

    def record_generation(self, event: GenerationEvent) -> None:
        return None

    async def close(self) -> None:
        return None

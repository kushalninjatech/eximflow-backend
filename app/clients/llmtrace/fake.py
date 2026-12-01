"""Recording tracer for tests."""

from __future__ import annotations

import uuid

from app.clients.llmtrace.base import GenerationEvent


class RecordingTracer:
    def __init__(self, *, fail: bool = False) -> None:
        self.events: list[GenerationEvent] = []
        self.fail = fail

    def trace_id_for(self, run_id: uuid.UUID) -> str:
        return run_id.hex

    def record_generation(self, event: GenerationEvent) -> None:
        if self.fail:
            raise RuntimeError("tracer down")
        self.events.append(event)

    async def close(self) -> None:
        return None

"""Live event fan-out port for SSE (ADR 0028). Vendor-free.

Domain events are published after their transaction commits, on one channel per tenant. API
processes subscribe per open `/stream` connection. Delivery is best effort: a client that misses
something resumes with `Last-Event-ID`, replayed from `domain_events` (the source of truth).
"""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Protocol

from pydantic import BaseModel, ConfigDict, JsonValue


class StreamMessage(BaseModel):
    model_config = ConfigDict(frozen=True)

    id: uuid.UUID
    tenant_id: uuid.UUID
    type: str
    subject_type: str
    subject_id: uuid.UUID | None = None
    actor_type: str
    actor_id: uuid.UUID | None = None
    created_at: datetime
    payload: dict[str, JsonValue]


class StreamSubscription(Protocol):
    async def next(self, timeout_s: float) -> StreamMessage | None:
        """The next message, or None when nothing arrived within `timeout_s`."""
        ...

    async def close(self) -> None: ...


class StreamBus(Protocol):
    async def publish(self, message: StreamMessage) -> None: ...

    async def subscribe(self, tenant_id: uuid.UUID) -> StreamSubscription: ...


class StreamUnavailableError(Exception):
    """The fan-out store can't be reached."""

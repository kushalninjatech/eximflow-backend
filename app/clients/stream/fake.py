"""In-memory stream bus: one process only (tests, local runs without Redis)."""

from __future__ import annotations

import asyncio
import contextlib
import uuid
from collections import defaultdict

from app.clients.stream.base import StreamMessage


class MemorySubscription:
    def __init__(self, bus: MemoryStreamBus, tenant_id: uuid.UUID) -> None:
        self._bus = bus
        self._tenant_id = tenant_id
        self.queue: asyncio.Queue[StreamMessage] = asyncio.Queue()

    async def next(self, timeout_s: float) -> StreamMessage | None:
        try:
            return await asyncio.wait_for(self.queue.get(), timeout=max(timeout_s, 0.0))
        except TimeoutError:
            return None

    async def close(self) -> None:
        with contextlib.suppress(KeyError):
            self._bus.subscribers[self._tenant_id].remove(self)


class MemoryStreamBus:
    def __init__(self) -> None:
        self.subscribers: dict[uuid.UUID, set[MemorySubscription]] = defaultdict(set)
        self.published: list[StreamMessage] = []

    async def publish(self, message: StreamMessage) -> None:
        self.published.append(message)
        for sub in list(self.subscribers.get(message.tenant_id, ())):
            sub.queue.put_nowait(message)

    async def subscribe(self, tenant_id: uuid.UUID) -> MemorySubscription:
        sub = MemorySubscription(self, tenant_id)
        self.subscribers[tenant_id].add(sub)
        return sub

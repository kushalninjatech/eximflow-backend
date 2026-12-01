"""Celery queue depth on the Redis broker (metrics and worker autoscaling, ADR 0066/0069).

Kombu's Redis transport keeps each queue as a list named after the queue, plus one list per
priority step (`<queue>\\x06\\x16<n>`) when priorities are used; all of them are summed.
"""

from __future__ import annotations

from collections.abc import Sequence
from typing import Protocol

from redis.asyncio import Redis

PRIORITY_SEP = "\x06\x16"
PRIORITY_STEPS = (3, 6, 9)


class QueueDepthProbe(Protocol):
    async def depths(self, queues: Sequence[str]) -> dict[str, int]: ...


class RedisQueueDepth:
    def __init__(self, client: Redis) -> None:
        self._client = client

    async def depths(self, queues: Sequence[str]) -> dict[str, int]:
        out: dict[str, int] = {}
        for queue in queues:
            keys = [queue, *(f"{queue}{PRIORITY_SEP}{n}" for n in PRIORITY_STEPS)]
            async with self._client.pipeline(transaction=False) as pipe:
                for key in keys:
                    pipe.llen(key)
                lengths = await pipe.execute()
            out[queue] = int(sum(lengths))
        return out

    async def close(self) -> None:
        await self._client.aclose()

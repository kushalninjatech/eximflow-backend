"""Redis pub/sub stream bus: one channel per tenant, `stream:<cell>:<tenant_id>`."""

from __future__ import annotations

import uuid

from pydantic import ValidationError
from redis.asyncio import Redis
from redis.asyncio.client import PubSub
from redis.exceptions import RedisError

from app.clients.stream.base import StreamMessage, StreamUnavailableError
from app.core.logging import get_logger

log = get_logger("stream")

# The shared client has a short socket timeout; poll in slices below it.
_POLL_SLICE_S = 1.0


class RedisSubscription:
    def __init__(self, pubsub: PubSub) -> None:
        self._pubsub = pubsub

    async def next(self, timeout_s: float) -> StreamMessage | None:
        try:
            raw = await self._pubsub.get_message(
                ignore_subscribe_messages=True, timeout=min(max(timeout_s, 0.0), _POLL_SLICE_S)
            )
        except RedisError as exc:
            raise StreamUnavailableError(type(exc).__name__) from exc
        if raw is None or raw.get("type") != "message":
            return None
        try:
            return StreamMessage.model_validate_json(raw["data"])
        except ValidationError:
            log.warning("stream_message_invalid")
            return None

    async def close(self) -> None:
        try:
            await self._pubsub.unsubscribe()
        finally:
            await self._pubsub.aclose()


class RedisStreamBus:
    def __init__(self, client: Redis, *, prefix: str) -> None:
        self._client = client
        self._prefix = prefix

    def channel(self, tenant_id: uuid.UUID) -> str:
        return f"{self._prefix}:{tenant_id}"

    async def publish(self, message: StreamMessage) -> None:
        try:
            await self._client.publish(self.channel(message.tenant_id), message.model_dump_json())
        except RedisError as exc:
            raise StreamUnavailableError(type(exc).__name__) from exc

    async def subscribe(self, tenant_id: uuid.UUID) -> RedisSubscription:
        pubsub = self._client.pubsub()
        try:
            await pubsub.subscribe(self.channel(tenant_id))
        except RedisError as exc:
            await pubsub.aclose()
            raise StreamUnavailableError(type(exc).__name__) from exc
        return RedisSubscription(pubsub)

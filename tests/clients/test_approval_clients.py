"""Messaging, rate-limit and stream ports: fakes behave like the contract, factories pick safely."""

from __future__ import annotations

import uuid
from datetime import UTC, datetime, timedelta

import pytest

from app.clients.messaging.base import MessagingError, OutboundMessage
from app.clients.messaging.factory import build_messaging_sender
from app.clients.messaging.fake import FakeMessagingSender, SimulatedCrashError
from app.clients.ratelimit.base import RateLimiterUnavailableError
from app.clients.ratelimit.factory import build_rate_limiter
from app.clients.ratelimit.fake import MemoryRateLimiter
from app.clients.ratelimit.redis import RedisRateLimiter
from app.clients.stream.factory import build_stream_bus
from app.clients.stream.fake import MemoryStreamBus
from app.clients.stream.redis import RedisStreamBus
from app.core import clock
from app.core.config import Settings
from app.core.constants import AppEnv, Channel
from app.core.exceptions import ConfigError

MESSAGE = OutboundMessage(
    tenant_id=uuid.uuid4(), channel=Channel.EMAIL, to=("ravi@bluewave.example",), body="Hi"
)


async def test_fake_sender_dedupes_by_idempotency_key() -> None:
    sender = FakeMessagingSender()
    first = await sender.send(MESSAGE, idempotency_key="k1")
    again = await sender.send(MESSAGE, idempotency_key="k1")
    assert not first.duplicate
    assert again.duplicate
    assert again.provider_message_id == first.provider_message_id
    assert list(sender.delivered) == ["k1"]
    assert sender.calls["k1"] == 2


async def test_fake_sender_scripted_failures_and_crash() -> None:
    sender = FakeMessagingSender(fail_next=[MessagingError("timeout", retryable=True)])
    with pytest.raises(MessagingError) as info:
        await sender.send(MESSAGE, idempotency_key="k")
    assert info.value.retryable
    assert info.value.code == "timeout"
    assert sender.delivered == {}
    sender.crash_after_send = True
    with pytest.raises(SimulatedCrashError):
        await sender.send(MESSAGE, idempotency_key="k")
    # The provider accepted it before the "crash": a retry is a deduplicated no-op.
    assert (await sender.send(MESSAGE, idempotency_key="k")).duplicate
    assert len(sender.delivered) == 1


async def test_memory_rate_limiter_windows() -> None:
    limiter = MemoryRateLimiter()
    at = datetime(2026, 12, 1, 9, 0, 10, tzinfo=UTC)
    with clock.frozen_at(at):
        assert (await limiter.hit("k", limit=2, window_s=60)).allowed
        assert (await limiter.hit("k", limit=2, window_s=60)).allowed
        refused = await limiter.hit("k", limit=2, window_s=60)
        assert not refused.allowed
        assert refused.retry_after_s == 50
        assert (await limiter.hit("other", limit=2, window_s=60)).allowed
    with clock.frozen_at(at + timedelta(seconds=50)):
        assert (await limiter.hit("k", limit=2, window_s=60)).allowed
    limiter.healthy = False
    with pytest.raises(RateLimiterUnavailableError):
        await limiter.hit("k", limit=2, window_s=60)


def _settings(**overrides: object) -> Settings:
    return Settings(_env_file=None, **overrides)  # type: ignore[arg-type,call-arg]


def test_factories_pick_implementations() -> None:
    test = _settings(app_env=AppEnv.TEST)
    assert isinstance(
        build_messaging_sender(test.model_copy(update={"messaging_provider": "fake"})),
        FakeMessagingSender,
    )
    assert isinstance(
        build_rate_limiter(test.model_copy(update={"rate_limiter": "memory"})), MemoryRateLimiter
    )
    assert isinstance(
        build_rate_limiter(test.model_copy(update={"rate_limiter": "redis"})), RedisRateLimiter
    )
    assert isinstance(
        build_stream_bus(test.model_copy(update={"stream_provider": "memory"})), MemoryStreamBus
    )
    assert isinstance(
        build_stream_bus(test.model_copy(update={"stream_provider": "redis"})), RedisStreamBus
    )


@pytest.mark.parametrize(
    ("builder", "field", "value"),
    [
        (build_messaging_sender, "messaging_provider", "fake"),
        (build_rate_limiter, "rate_limiter", "memory"),
        (build_stream_bus, "stream_provider", "memory"),
        (build_messaging_sender, "messaging_provider", "carrier-pigeon"),
        (build_rate_limiter, "rate_limiter", "nope"),
        (build_stream_bus, "stream_provider", "nope"),
    ],
)
def test_factories_refuse_fakes_in_production_and_unknown_providers(
    builder: object, field: str, value: str
) -> None:
    prod = _settings(app_env=AppEnv.PRODUCTION).model_copy(update={field: value})
    with pytest.raises(ConfigError):
        builder(prod)  # type: ignore[operator]


def test_redis_bus_channel_is_per_tenant() -> None:
    bus = RedisStreamBus(None, prefix="stream:cell-1")  # type: ignore[arg-type]
    tenant = uuid.uuid4()
    assert bus.channel(tenant) == f"stream:cell-1:{tenant}"

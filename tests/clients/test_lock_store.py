"""The lock store port (ADR 0211): one holder per key, release only by its token, flags."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest

from app.clients.locks.base import LockStoreUnavailableError
from app.clients.locks.factory import build_lock_store
from app.clients.locks.fake import MemoryLockStore
from app.clients.locks.redis import RedisLockStore
from app.core import clock
from app.core.config import get_settings
from app.core.exceptions import ConfigError

T0 = datetime(2026, 12, 2, 9, 0, tzinfo=UTC)


async def test_one_holder_at_a_time_and_release_by_token_only() -> None:
    store = MemoryLockStore()
    token = await store.acquire("k", 60)
    assert token is not None
    assert await store.acquire("k", 60) is None
    assert await store.release("k", "someone-else") is False
    assert store.held("k")
    assert await store.release("k", token) is True
    assert not store.held("k")
    assert await store.acquire("k", 60) is not None
    assert await store.release("other", "x") is False


async def test_a_lock_expires_on_its_own() -> None:
    store = MemoryLockStore()
    with clock.frozen_at(T0):
        first = await store.acquire("k", 60)
    with clock.frozen_at(T0 + timedelta(seconds=61)):
        second = await store.acquire("k", 60)
        assert second is not None
        assert second != first
        # The old holder can no longer free the new holder's lock.
        assert first is not None
        assert await store.release("k", first) is False


async def test_flags_are_taken_once_and_expire() -> None:
    store = MemoryLockStore()
    assert await store.take_flag("f") is False
    await store.set_flag("f", 60)
    assert await store.take_flag("f") is True
    assert await store.take_flag("f") is False
    with clock.frozen_at(T0):
        await store.set_flag("g", 10)
    with clock.frozen_at(T0 + timedelta(seconds=11)):
        assert await store.take_flag("g") is False


async def test_an_unreachable_store_fails_closed() -> None:
    store = MemoryLockStore()
    store.healthy = False
    for call in (
        store.acquire("k", 1),
        store.release("k", "t"),
        store.set_flag("f", 1),
        store.take_flag("f"),
    ):
        with pytest.raises(LockStoreUnavailableError):
            await call


def test_factory_builds_each_store() -> None:
    settings = get_settings()
    assert isinstance(
        build_lock_store(settings.model_copy(update={"lock_store": "memory"})), MemoryLockStore
    )
    assert isinstance(
        build_lock_store(settings.model_copy(update={"lock_store": "redis"})), RedisLockStore
    )
    with pytest.raises(ConfigError):
        build_lock_store(settings.model_copy(update={"lock_store": "nope"}))

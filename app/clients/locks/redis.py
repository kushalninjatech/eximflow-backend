"""Redis `LockStore`: SET NX PX for the lock, a compare-and-delete script to release it (only the
holder's token frees the key), GETDEL for flags."""

from __future__ import annotations

import secrets

from redis.asyncio import Redis
from redis.exceptions import RedisError

from app.clients.locks.base import LockStoreUnavailableError

# Delete the key only if it still holds our token (another holder after expiry keeps it).
_RELEASE = """
if redis.call('get', KEYS[1]) == ARGV[1] then
    return redis.call('del', KEYS[1])
end
return 0
"""


class RedisLockStore:
    def __init__(self, client: Redis) -> None:
        self._client = client

    async def acquire(self, key: str, ttl_s: int) -> str | None:
        token = secrets.token_hex(16)
        try:
            taken = await self._client.set(key, token, nx=True, px=ttl_s * 1000)
        except RedisError as exc:
            raise LockStoreUnavailableError(type(exc).__name__) from exc
        return token if taken else None

    async def release(self, key: str, token: str) -> bool:
        try:
            deleted = await self._client.eval(_RELEASE, 1, key, token)
        except RedisError as exc:
            raise LockStoreUnavailableError(type(exc).__name__) from exc
        return bool(deleted)

    async def set_flag(self, key: str, ttl_s: int) -> None:
        try:
            await self._client.set(key, "1", ex=ttl_s)
        except RedisError as exc:
            raise LockStoreUnavailableError(type(exc).__name__) from exc

    async def take_flag(self, key: str) -> bool:
        try:
            value = await self._client.getdel(key)
        except RedisError as exc:
            raise LockStoreUnavailableError(type(exc).__name__) from exc
        return value is not None

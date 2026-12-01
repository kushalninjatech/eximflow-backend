"""Single-flight locks and re-run flags (desk turns, ADR 0211). Vendor-free.

`acquire` returns a token only to one holder at a time; the lock expires on its own after its TTL
so a crashed worker never blocks a key for good. `release` frees it only for the token's holder.
A flag records "run again when the holder is done" (an event arrived mid-turn).
"""

from __future__ import annotations

from typing import Protocol


class LockStore(Protocol):
    async def acquire(self, key: str, ttl_s: int) -> str | None:
        """A token when this caller now holds `key`, None when someone else does."""
        ...

    async def release(self, key: str, token: str) -> bool:
        """Free `key` if `token` still holds it (True), else leave it (False)."""
        ...

    async def set_flag(self, key: str, ttl_s: int) -> None: ...

    async def take_flag(self, key: str) -> bool:
        """Clear the flag and say whether it was set."""
        ...


class LockStoreUnavailableError(Exception):
    """The lock store can't be reached: callers don't run the guarded work (fail closed)."""

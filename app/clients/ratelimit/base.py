"""Fixed-window rate limiter port (per-recipient send limits, ADR 0027). Vendor-free.

Keys are built by the caller and always contain the tenant id.
"""

from __future__ import annotations

from typing import Protocol

from pydantic import BaseModel, ConfigDict


class RateDecision(BaseModel):
    model_config = ConfigDict(frozen=True)

    allowed: bool
    # Seconds until the current window ends (when not allowed).
    retry_after_s: int = 0


class RateLimiter(Protocol):
    async def hit(self, key: str, *, limit: int, window_s: int) -> RateDecision:
        """Count one use of `key` in the current window; refuse once `limit` is reached."""
        ...


class RateLimiterUnavailableError(Exception):
    """The counter store can't be reached. Callers fail closed (hold the send and retry)."""

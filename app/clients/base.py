"""Shared client contracts."""

from __future__ import annotations

from typing import Protocol


class Pingable(Protocol):
    """A dependency that can report readiness. `ping` raises when unhealthy."""

    async def ping(self) -> None: ...

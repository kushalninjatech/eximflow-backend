"""Vector store interface (ADR 0005).

M0 needs readiness only. Upsert/search land in M4 behind `VectorRepository`,
whose every method takes a `TenantContext` and adds the tenant filter.
"""

from __future__ import annotations

from typing import Protocol


class VectorStore(Protocol):
    async def ping(self) -> None: ...

    async def close(self) -> None: ...

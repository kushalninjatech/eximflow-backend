"""Object storage interface. Keys are always scoped under the tenant (`tenant_key`)."""

from __future__ import annotations

from datetime import timedelta
from typing import Protocol

from app.core.tenancy import TenantContext


def tenant_key(ctx: TenantContext, key: str) -> str:
    if not key or key.startswith("/") or ".." in key.split("/"):
        raise ValueError(f"invalid object key: {key!r}")
    return f"tenants/{ctx.tenant_id}/{key}"


class ObjectStorage(Protocol):
    async def ping(self) -> None: ...

    async def ensure_bucket(self) -> None: ...

    async def put(self, ctx: TenantContext, key: str, data: bytes, content_type: str) -> None: ...

    async def get(self, ctx: TenantContext, key: str) -> bytes: ...

    async def signed_url(self, ctx: TenantContext, key: str, expires: timedelta) -> str: ...

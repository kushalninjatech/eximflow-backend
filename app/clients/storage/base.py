"""Object storage interface. Keys are always scoped under the tenant (`tenant_key`)."""

from __future__ import annotations

from collections.abc import Sequence
from datetime import timedelta
from typing import Protocol
from urllib.parse import quote

from app.core.tenancy import TenantContext


def tenant_root(ctx: TenantContext) -> str:
    return f"tenants/{ctx.tenant_id}/"


def tenant_key(ctx: TenantContext, key: str) -> str:
    if not key or key.startswith("/") or ".." in key.split("/"):
        raise ValueError(f"invalid object key: {key!r}")
    return f"tenants/{ctx.tenant_id}/{key}"


class ObjectStorage(Protocol):
    async def ping(self) -> None: ...

    async def ensure_bucket(self) -> None: ...

    async def put(self, ctx: TenantContext, key: str, data: bytes, content_type: str) -> None: ...

    async def get(self, ctx: TenantContext, key: str) -> bytes: ...

    async def size(self, ctx: TenantContext, key: str) -> int | None:
        """The object's size in bytes without reading it; None when there is no such object."""
        ...

    async def list_keys(self, ctx: TenantContext, prefix: str = "") -> list[str]:
        """Keys under the tenant (relative to its root, as `put` takes them), optionally under
        `prefix`. Used by workspace export and deletion (ADR 0068)."""
        ...

    async def delete(self, ctx: TenantContext, keys: Sequence[str]) -> None:
        """Delete the tenant's objects at `keys`; missing keys are ignored."""
        ...

    async def signed_url(
        self,
        ctx: TenantContext,
        key: str,
        expires: timedelta,
        *,
        download_name: str | None = None,
    ) -> str:
        """A short-lived GET URL. With `download_name`, the response is an attachment with that
        filename (`content_disposition`)."""
        ...


def content_disposition(filename: str) -> str:
    """RFC 6266 attachment header: an ASCII fallback plus the UTF-8 name (RFC 5987)."""
    cleaned = "".join(c for c in filename if c.isprintable() and c not in "\\/\r\n") or "file"
    ascii_name = "".join(c if c.isascii() and c not in '"%;' else "_" for c in cleaned)
    return f"attachment; filename=\"{ascii_name}\"; filename*=UTF-8''{quote(cleaned, safe='')}"

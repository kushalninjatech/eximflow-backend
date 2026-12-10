from __future__ import annotations

from collections.abc import Sequence
from datetime import timedelta
from urllib.parse import quote

from app.clients.storage.base import content_disposition, tenant_key, tenant_root
from app.core.exceptions import NotFoundError
from app.core.tenancy import TenantContext


class FakeStorage:
    def __init__(self) -> None:
        self.objects: dict[str, tuple[bytes, str]] = {}
        self.healthy = True

    async def ping(self) -> None:
        if not self.healthy:
            raise ConnectionError("fake storage is down")

    async def ensure_bucket(self) -> None:
        return None

    async def put(self, ctx: TenantContext, key: str, data: bytes, content_type: str) -> None:
        self.objects[tenant_key(ctx, key)] = (data, content_type)

    async def get(self, ctx: TenantContext, key: str) -> bytes:
        try:
            return self.objects[tenant_key(ctx, key)][0]
        except KeyError:
            raise NotFoundError("object not found") from None

    async def size(self, ctx: TenantContext, key: str) -> int | None:
        found = self.objects.get(tenant_key(ctx, key))
        return None if found is None else len(found[0])

    async def list_keys(self, ctx: TenantContext, prefix: str = "") -> list[str]:
        root = tenant_root(ctx)
        return sorted(k[len(root) :] for k in self.objects if k.startswith(root + prefix))

    async def delete(self, ctx: TenantContext, keys: Sequence[str]) -> None:
        for key in keys:
            self.objects.pop(tenant_key(ctx, key), None)

    async def signed_url(
        self,
        ctx: TenantContext,
        key: str,
        expires: timedelta,
        *,
        download_name: str | None = None,
    ) -> str:
        url = f"fake://{tenant_key(ctx, key)}?expires={int(expires.total_seconds())}"
        if download_name is not None:
            url += "&download=" + quote(content_disposition(download_name), safe="")
        return url

"""Lookups of already-seeded records, loaded lazily through the API (never the repositories)."""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

from app.seed.demo_data import USERS

if TYPE_CHECKING:
    from app.seed.demo import DemoClient

PAGE = 200
_MAX_PAGES = 100
_USER_KEYS = {u.email: u.key for u in USERS}


class WorkspaceRefs:
    """Parties by display name, products by SKU, sales orders by number, shipments by ref and
    users by key. Each map loads on first use and is cached for the module run."""

    def __init__(self, api: DemoClient) -> None:
        self._api = api
        self._cache: dict[str, dict[str, dict[str, Any]]] = {}

    async def _pages(self, url: str, **params: Any) -> list[dict[str, Any]]:
        items: list[dict[str, Any]] = []
        cursor: str | None = None
        for _ in range(_MAX_PAGES):
            extra = {"cursor": cursor} if cursor else {}
            page = await self._api.get(url, limit=PAGE, **params, **extra)
            items.extend(page["items"])
            cursor = page.get("next_cursor")
            if not cursor:
                break
        return items

    async def _load(
        self, name: str, url: str, key: str, **params: Any
    ) -> dict[str, dict[str, Any]]:
        if name not in self._cache:
            rows = await self._pages(url, **params)
            self._cache[name] = {str(r[key]): r for r in rows if r.get(key)}
        return self._cache[name]

    async def parties(self) -> dict[str, dict[str, Any]]:
        if "parties" not in self._cache:
            rows = await self._pages("parties", include_inactive=True)
            self._cache["parties"] = {r.get("display_name") or r["legal_name"]: r for r in rows}
        return self._cache["parties"]

    async def products(self) -> dict[str, dict[str, Any]]:
        return await self._load("products", "products", "sku")

    async def sales_orders(self) -> dict[str, dict[str, Any]]:
        return await self._load("sales_orders", "orders/sales-orders", "ref")

    async def shipments(self) -> dict[str, dict[str, Any]]:
        return await self._load("shipments", "shipments", "ref")

    async def users(self) -> dict[str, dict[str, Any]]:
        """Workspace members by demo user key (`owner`, `ops2`, ...); a member the demo does not
        know by email is keyed by its role."""
        if "users" not in self._cache:
            members = await self._api.get("workspace/members")
            self._cache["users"] = {_USER_KEYS.get(m["email"], str(m["role"])): m for m in members}
        return self._cache["users"]

    def forget(self) -> None:
        """Drop the caches (after a module creates records it wants to look up again)."""
        self._cache.clear()

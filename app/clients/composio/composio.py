"""Composio adapter over the official SDK (composio==0.34.0, pinned in uv.lock).

The SDK is synchronous; every call runs in a worker thread so the event loop never blocks.
Errors are mapped to `ComposioUnavailableError` (retry) or `ComposioRejectedError` (don't).
"""

from __future__ import annotations

import asyncio
from collections.abc import Callable
from typing import Any

from pydantic import JsonValue

from app.clients.composio.base import (
    AccountState,
    ComposioError,
    ComposioRejectedError,
    ComposioUnavailableError,
    ConnectionLink,
    ToolResult,
)


def _map_error(exc: Exception) -> ComposioError:
    from composio import exceptions as cx
    from composio_client import (
        APIConnectionError,
        APIStatusError,
        InternalServerError,
        RateLimitError,
    )

    name = type(exc).__name__
    if isinstance(exc, RateLimitError):
        # 429: refused before processing, so a send certainly didn't happen (ADR 0040).
        return ComposioUnavailableError(name, not_sent=True)
    if isinstance(exc, APIConnectionError | InternalServerError | TimeoutError):
        return ComposioUnavailableError(name)
    if isinstance(exc, cx.ComposioSDKTimeoutError):
        return ComposioUnavailableError(name)
    if isinstance(exc, APIStatusError):
        return ComposioRejectedError(f"{name} {exc.status_code}")
    return ComposioRejectedError(name)


class ComposioSDKClient:
    def __init__(self, api_key: str) -> None:
        from composio import Composio

        self._sdk: Any = Composio(api_key=api_key)

    async def _call[T](self, fn: Callable[[], T]) -> T:
        try:
            return await asyncio.to_thread(fn)
        except ComposioError:
            raise
        except Exception as exc:
            raise _map_error(exc) from exc

    async def create_connect_link(
        self, *, user_id: str, auth_config_id: str, callback_url: str | None
    ) -> ConnectionLink:
        request = await self._call(
            lambda: self._sdk.connected_accounts.link(
                user_id, auth_config_id, callback_url=callback_url, allow_multiple=True
            )
        )
        return ConnectionLink(
            account_id=str(request.id),
            redirect_url=getattr(request, "redirect_url", None),
            status=str(getattr(request, "status", "INITIATED")),
        )

    async def get_account(self, account_id: str) -> AccountState:
        account = await self._call(lambda: self._sdk.connected_accounts.get(account_id))
        toolkit = getattr(getattr(account, "toolkit", None), "slug", None)
        return AccountState(account_id=account_id, status=str(account.status), toolkit=toolkit)

    async def delete_account(self, account_id: str) -> None:
        await self._call(lambda: self._sdk.connected_accounts.delete(account_id))

    async def create_trigger(
        self, *, slug: str, account_id: str, config: dict[str, JsonValue]
    ) -> str:
        response = await self._call(
            lambda: self._sdk.triggers.create(
                slug, connected_account_id=account_id, trigger_config=config
            )
        )
        return str(response.trigger_id)

    async def execute(
        self, slug: str, *, account_id: str, arguments: dict[str, JsonValue]
    ) -> ToolResult:
        response = await self._call(
            lambda: self._sdk.tools.execute(slug, arguments, connected_account_id=account_id)
        )
        data = response.get("data") if isinstance(response, dict) else None
        return ToolResult(
            successful=bool(response.get("successful")) if isinstance(response, dict) else False,
            data=data if isinstance(data, dict) else {},
            error=str(response.get("error"))[:300]
            if isinstance(response, dict) and response.get("error")
            else None,
        )

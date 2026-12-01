"""Composio adapter over the official SDK (composio==0.34.0, pinned in uv.lock).

The SDK is synchronous; every call runs in a worker thread so the event loop never blocks.
Errors are mapped to `ComposioUnavailableError` (retry) or `ComposioRejectedError` (don't).

ADR 0108:

- Every `tools.execute` carries the toolkit version pinned in `COMPOSIO_TOOLKIT_VERSIONS` (also
  given to the SDK as `toolkit_versions`, so schema lookups and triggers use the same pins). A
  slug whose toolkit has no pin is refused here; `dangerously_skip_version_check` is never used.
- The tool's schema is fetched (and cached by the SDK) before the first execute of each slug, as
  its own step: a failure there certainly sent nothing (`not_sent=True`), whereas a failure inside
  `execute` may have reached the provider.
- Files are staged by hand: `client.files.create_presigned_url(...)` then a PUT of the bytes with
  the same Content-Type (plus `x-ms-blob-type: BlockBlob` when the storage backend is Azure). The
  SDK's automatic upload/download (`dangerously_allow_auto_upload_download_files`) stays off.
- Downloads and uploads go through the SDK's SSRF guard (`composio.utils.url_safety`): the address
  is resolved, checked against internal ranges and pinned, and every redirect hop is checked.
- SDK telemetry is off (`allow_tracking=False`): its error reports would leave our network.
"""

from __future__ import annotations

import asyncio
import hashlib
import socket
from collections.abc import Callable, Mapping
from typing import Any, Protocol

from pydantic import JsonValue

from app.clients.composio.base import (
    AccountState,
    ComposioError,
    ComposioRejectedError,
    ComposioUnavailableError,
    ConnectionLink,
    RemoteFile,
    StagedFile,
    ToolResult,
    toolkit_of,
)

# Seconds: connect, then read (between bytes) for presigned uploads and downloads.
TRANSFER_TIMEOUT = (10.0, 60.0)
_CHUNK = 64 * 1024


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


def _blocked(exc: Exception, what: str, *, not_sent: bool = False) -> ComposioError:
    """The SSRF guard refused the address. A host that didn't resolve may resolve later (retry);
    an internal or malformed address never will."""
    if isinstance(exc.__cause__, socket.gaierror):
        return ComposioUnavailableError(f"{what}: host not resolved", not_sent=not_sent)
    return ComposioRejectedError(f"{what} address refused")


class FileTransfer(Protocol):
    """The HTTP side of file staging and downloads (blocking; runs in a worker thread)."""

    def put(self, url: str, data: bytes, headers: Mapping[str, str]) -> None: ...

    def get(self, url: str, *, max_bytes: int) -> bytes: ...


class SafeHttpTransfer:
    """`FileTransfer` through the SDK's SSRF-safe requester (pinned address, checked redirects)."""

    def put(self, url: str, data: bytes, headers: Mapping[str, str]) -> None:
        import requests
        from composio.exceptions import BlockedInternalUrlError
        from composio.utils.url_safety import safe_request

        try:
            response = safe_request(
                "PUT", url, data=data, headers=dict(headers), timeout=TRANSFER_TIMEOUT
            )
        except BlockedInternalUrlError as exc:
            raise _blocked(exc, "upload", not_sent=True) from exc
        except requests.RequestException as exc:
            raise ComposioUnavailableError(type(exc).__name__, not_sent=True) from exc
        status = response.status_code
        response.close()
        if status >= 500 or status == 429:
            raise ComposioUnavailableError(f"upload {status}", not_sent=True)
        if not 200 <= status < 300:
            # 403 SignatureDoesNotMatch (content type or expired URL), 400, 413...
            raise ComposioRejectedError(f"upload {status}")

    def get(self, url: str, *, max_bytes: int) -> bytes:
        import requests
        from composio.exceptions import BlockedInternalUrlError
        from composio.utils.url_safety import parse_content_length, safe_request

        try:
            response = safe_request("GET", url, stream=True, timeout=TRANSFER_TIMEOUT)
        except BlockedInternalUrlError as exc:
            raise _blocked(exc, "download") from exc
        except requests.RequestException as exc:
            raise ComposioUnavailableError(type(exc).__name__) from exc
        try:
            status = response.status_code
            if status >= 500 or status == 429:
                raise ComposioUnavailableError(f"download {status}")
            if status != 200:
                raise ComposioRejectedError(f"download {status}")
            declared = parse_content_length(response.headers.get("Content-Length"))
            if declared is not None and declared > max_bytes:
                raise ComposioRejectedError("file too large")
            body = bytearray()
            for chunk in response.iter_content(chunk_size=_CHUNK):
                body.extend(chunk)
                if len(body) > max_bytes:  # the streamed count is what counts, not the header
                    raise ComposioRejectedError("file too large")
            return bytes(body)
        except requests.RequestException as exc:
            raise ComposioUnavailableError(type(exc).__name__) from exc
        finally:
            response.close()


class ComposioSDKClient:
    def __init__(
        self,
        api_key: str,
        *,
        toolkit_versions: Mapping[str, str],
        sdk: Any | None = None,
        transfer: FileTransfer | None = None,
    ) -> None:
        self._versions = {k.lower(): v for k, v in toolkit_versions.items()}
        if sdk is None:
            from composio import Composio

            sdk = Composio(
                api_key=api_key, toolkit_versions=dict(self._versions), allow_tracking=False
            )
        self._sdk: Any = sdk
        self._transfer: FileTransfer = transfer or SafeHttpTransfer()
        self._schemas: set[str] = set()

    async def _call[T](self, fn: Callable[[], T]) -> T:
        try:
            return await asyncio.to_thread(fn)
        except ComposioError:
            raise
        except Exception as exc:
            raise _map_error(exc) from exc

    async def _before_send[T](self, fn: Callable[[], T]) -> T:
        """A step that never reaches the provider's recipients: any transient failure is
        certainly not a send."""
        try:
            return await self._call(fn)
        except ComposioUnavailableError as exc:
            raise ComposioUnavailableError(str(exc), not_sent=True) from exc

    def _pin(self, slug: str) -> tuple[str, str]:
        toolkit = toolkit_of(slug)
        version = self._versions.get(toolkit) if toolkit else None
        if toolkit is None or version is None:
            raise ComposioRejectedError(f"no pinned toolkit version for {slug}")
        return toolkit, version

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

    async def _ensure_schema(self, slug: str) -> None:
        """`tools.execute` looks the tool up first; doing it here keeps that lookup's failures
        apart from the provider call's. The SDK caches the schema per slug and process."""
        if slug in self._schemas:
            return
        tools = self._sdk.tools
        tool = await self._before_send(lambda: tools.get_raw_composio_tool_by_slug(slug))
        cache = getattr(tools, "_tool_schemas", None)
        if isinstance(cache, dict):
            cache.setdefault(slug, tool)
        self._schemas.add(slug)

    async def execute(
        self, slug: str, *, account_id: str, arguments: dict[str, JsonValue]
    ) -> ToolResult:
        _, version = self._pin(slug)
        await self._ensure_schema(slug)
        response = await self._call(
            lambda: self._sdk.tools.execute(
                slug, arguments, connected_account_id=account_id, version=version
            )
        )
        data = response.get("data") if isinstance(response, dict) else None
        return ToolResult(
            successful=bool(response.get("successful")) if isinstance(response, dict) else False,
            data=data if isinstance(data, dict) else {},
            error=str(response.get("error"))[:300]
            if isinstance(response, dict) and response.get("error")
            else None,
        )

    async def stage_file(
        self, *, tool_slug: str, filename: str, mimetype: str, content: bytes
    ) -> StagedFile:
        toolkit, _ = self._pin(tool_slug)
        md5 = hashlib.md5(content, usedforsecurity=False).hexdigest()
        files = self._sdk.client.files
        meta = await self._before_send(
            lambda: files.create_presigned_url(
                toolkit_slug=toolkit,
                tool_slug=tool_slug,
                filename=filename,
                mimetype=mimetype,
                md5=md5,
            )
        )
        # The PUT must repeat the Content-Type the URL was signed with (403 otherwise).
        # TODO(verify): which backend a live project gets (S3 or Azure), and how long a staged
        # s3key stays usable; we stage again on every attempt, so we never rely on reuse.
        headers = {"Content-Type": mimetype}
        backend = getattr(getattr(meta, "metadata", None), "storage_backend", None)
        if backend == "azure_blob_storage":
            headers["x-ms-blob-type"] = "BlockBlob"
        url = str(meta.new_presigned_url)
        await self._before_send(lambda: self._transfer.put(url, content, headers))
        return StagedFile(name=filename, mimetype=mimetype, s3key=str(meta.key))

    async def download_file(self, file: RemoteFile, *, max_bytes: int) -> bytes:
        if not file.s3url.startswith("https://"):
            raise ComposioRejectedError("download address refused")
        return await self._call(lambda: self._transfer.get(file.s3url, max_bytes=max_bytes))

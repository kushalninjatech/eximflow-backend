"""Webhook delivery over HTTPS with httpx (ADR 0147).

Server-side request forgery is the risk of letting customers choose a URL we call. So:
- the host is resolved here and every address must be public (no loopback, private, link-local
  cloud metadata, CGNAT...), unless private targets are allowed (development and tests only);
- the connection goes to the address we checked (no second DNS lookup an attacker could
  rebind), with the original host in `Host` and as the TLS server name, so certificates are
  still verified against it (httpcore's `sni_hostname` extension, httpcore 1.0.9);
- redirects are not followed (a 3xx is a failed delivery);
- only the first bytes of the answer are read.
"""

from __future__ import annotations

import asyncio
import ipaddress
import socket
import time
from collections.abc import Awaitable, Callable, Mapping
from urllib.parse import urlsplit, urlunsplit

import httpx

from app.clients.webhooks.base import WebhookResponse, WebhookTransport, WebhookTransportError
from app.core.platform_constants import RESPONSE_EXCERPT_MAX
from app.core.webhook_delivery import is_public_address


async def _resolve(host: str, port: int) -> list[str]:
    try:
        ipaddress.ip_address(host)
    except ValueError:
        pass
    else:
        return [host]
    loop = asyncio.get_running_loop()
    infos = await loop.getaddrinfo(host, port, type=socket.SOCK_STREAM)
    return list(dict.fromkeys(str(info[4][0]) for info in infos))


Resolver = Callable[[str, int], Awaitable[list[str]]]


class HttpxWebhookTransport(WebhookTransport):
    def __init__(
        self,
        *,
        allow_private: bool = False,
        transport: httpx.AsyncBaseTransport | None = None,
        resolver: Resolver | None = None,
    ) -> None:
        self._allow_private = allow_private
        # Tests pass httpx.MockTransport and a resolver; production uses httpx's own and DNS.
        self._transport = transport
        self._resolve = resolver or _resolve

    async def post(
        self, url: str, *, body: bytes, headers: Mapping[str, str], timeout_s: float
    ) -> WebhookResponse:
        parts = urlsplit(url)
        host = parts.hostname or ""
        port = parts.port or (443 if parts.scheme == "https" else 80)
        started = time.monotonic()
        try:
            addresses = await self._resolve(host, port)
        except OSError as exc:
            raise WebhookTransportError(f"dns: {type(exc).__name__}") from exc
        if not addresses:
            raise WebhookTransportError("dns: no address")
        if not self._allow_private and not all(is_public_address(a) for a in addresses):
            raise WebhookTransportError("blocked: private address", blocked=True)
        target, extensions, sent_headers = url, {}, dict(headers)
        if self._transport is None:
            # Pin the checked address; keep the name for Host and TLS verification.
            address = addresses[0]
            literal = f"[{address}]" if ":" in address else address
            netloc = f"{literal}:{port}" if parts.port else literal
            target = urlunsplit((parts.scheme, netloc, parts.path or "/", parts.query, ""))
            sent_headers["host"] = parts.netloc.rsplit("@", 1)[-1]
            if parts.scheme == "https":
                extensions = {"sni_hostname": host}
        try:
            async with httpx.AsyncClient(
                transport=self._transport, follow_redirects=False, timeout=timeout_s
            ) as client:
                request = client.build_request(
                    "POST", target, content=body, headers=sent_headers, extensions=extensions
                )
                response = await client.send(request, stream=True)
                try:
                    chunk = b""
                    async for part in response.aiter_bytes():
                        chunk += part
                        if len(chunk) >= RESPONSE_EXCERPT_MAX:
                            break
                finally:
                    await response.aclose()
        except httpx.HTTPError as exc:
            elapsed = int((time.monotonic() - started) * 1000)
            raise WebhookTransportError(f"http: {type(exc).__name__}", duration_ms=elapsed) from exc
        elapsed = int((time.monotonic() - started) * 1000)
        excerpt = chunk[:RESPONSE_EXCERPT_MAX].decode("utf-8", errors="replace") or None
        return WebhookResponse(response.status_code, elapsed, excerpt)

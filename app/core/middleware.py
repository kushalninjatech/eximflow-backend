"""HTTP middleware — cross-cutting per-request setup, registered in create_app().

request-context: one id per request on the structlog contextvars, `request.state` and the
`x-request-id` response header, so every log line and the problem+json `traceId` carry the SAME id.
An id from the load balancer is reused when it is safe. Tenant/user are bound later, in the auth
dependency.
"""

from __future__ import annotations

import re
from typing import TYPE_CHECKING

import structlog

from app.core.ids import new_id

if TYPE_CHECKING:
    from starlette.types import ASGIApp, Message, Receive, Scope, Send

REQUEST_ID_HEADER = "x-request-id"
_SAFE_REQUEST_ID = re.compile(r"^[A-Za-z0-9._-]{1,128}$")


class RequestContextMiddleware:
    """Pure-ASGI (not BaseHTTPMiddleware), so request-scoped contextvars survive for the whole
    lifetime of a streamed (SSE) response."""

    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        incoming = dict(scope["headers"]).get(REQUEST_ID_HEADER.encode(), b"").decode("latin-1")
        request_id = incoming if _SAFE_REQUEST_ID.fullmatch(incoming) else new_id().hex
        scope.setdefault("state", {})["request_id"] = request_id

        async def send_with_id(message: Message) -> None:
            if message["type"] == "http.response.start":
                headers = message.setdefault("headers", [])
                headers.append((REQUEST_ID_HEADER.encode(), request_id.encode()))
            await send(message)

        structlog.contextvars.clear_contextvars()
        # http_* prefixes avoid shadowing call-site log fields.
        structlog.contextvars.bind_contextvars(
            request_id=request_id, http_method=scope["method"], http_path=scope["path"]
        )
        try:
            await self.app(scope, receive, send_with_id)
        finally:
            structlog.contextvars.clear_contextvars()

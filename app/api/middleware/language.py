"""The language of a request's copy (ADR 0419).

Pure ASGI (like `RequestContextMiddleware`), so the language scope lasts for the whole response,
streamed ones included. It opens a copy-language scope from `Accept-Language` (best match among
the API languages, else English); authentication then lets the member's profile language win
(`use_member_language`). Every response says which language it answered in (`Content-Language`),
unless the route already set one (a document in its own language), and `Vary: Accept-Language`,
since the body depends on that header. A 500 built by Starlette's outermost error middleware is
outside this scope: English, without these headers.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from app.core.localization import install, request_language

if TYPE_CHECKING:
    from starlette.types import ASGIApp, Message, Receive, Scope, Send

ACCEPT_LANGUAGE = b"accept-language"
CONTENT_LANGUAGE = b"content-language"
VARY = b"vary"


def _with_vary(headers: list[tuple[bytes, bytes]]) -> list[tuple[bytes, bytes]]:
    """`Accept-Language` added to the response's `Vary` (merged into an existing one)."""
    for i, (name, value) in enumerate(headers):
        if name.lower() == VARY:
            tokens = {t.strip().lower() for t in value.split(b",")}
            if b"accept-language" not in tokens and b"*" not in tokens:
                headers[i] = (name, value + b", Accept-Language")
            return headers
    headers.append((VARY, b"Accept-Language"))
    return headers


class LanguageMiddleware:
    def __init__(self, app: ASGIApp) -> None:
        self.app = app
        # Catalogs are read and checked once, at start-up; never per request.
        install()

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        header = dict(scope["headers"]).get(ACCEPT_LANGUAGE, b"").decode("latin-1")
        with request_language(header) as selection:

            async def send_with_language(message: Message) -> None:
                if message["type"] == "http.response.start":
                    headers = message.setdefault("headers", [])
                    if not any(name.lower() == CONTENT_LANGUAGE for name, _ in headers):
                        headers.append((CONTENT_LANGUAGE, selection.language.encode()))
                    _with_vary(headers)
                await send(message)

            await self.app(scope, receive, send_with_language)

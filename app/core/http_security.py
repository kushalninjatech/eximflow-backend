"""HTTP hardening middleware (ADR 0066, OWASP ASVS L2 V13/V14): security headers, request body size
limits and strict request content types.

All three are pure ASGI (not BaseHTTPMiddleware), so streamed (SSE) responses are untouched, and
they answer with RFC 9457 problem+json like every other error.
"""

from __future__ import annotations

import json
import re
from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from typing import TYPE_CHECKING

from app.core.constants import ErrorClass
from app.core.exceptions import PROBLEM_BASE, PROBLEM_MEDIA_TYPE, PayloadTooLargeError

if TYPE_CHECKING:
    from starlette.types import ASGIApp, Message, Receive, Scope, Send

# ---------------------------------------------------------------- problem responses (pre-routing)

_TITLES = {
    ErrorClass.PAYLOAD_TOO_LARGE: "The request is too large",
    ErrorClass.UNSUPPORTED_MEDIA_TYPE: "This content type isn't supported",
}


async def send_problem(
    scope: Scope, send: Send, status: int, error_class: ErrorClass, detail: str
) -> None:
    body: dict[str, object] = {
        "type": PROBLEM_BASE + error_class.value,
        "title": _TITLES.get(error_class, "Request failed"),
        "status": status,
        "detail": detail,
        "instance": scope.get("path", ""),
    }
    request_id = scope.get("state", {}).get("request_id")
    if isinstance(request_id, str):
        body["traceId"] = request_id
    payload = json.dumps(body).encode()
    await send(
        {
            "type": "http.response.start",
            "status": status,
            "headers": [
                (b"content-type", PROBLEM_MEDIA_TYPE.encode()),
                (b"content-length", str(len(payload)).encode()),
                (b"connection", b"close"),
            ],
        }
    )
    await send({"type": "http.response.body", "body": payload})


def _header(scope: Scope, name: bytes) -> str | None:
    for key, value in scope.get("headers", ()):
        if key == name:
            return bytes(value).decode("latin-1")
    return None


# ---------------------------------------------------------------- security headers

API_CSP = "default-src 'none'; frame-ancestors 'none'; base-uri 'none'; form-action 'none'"
# Interactive docs (development only) load Swagger UI from a CDN.
_DOCS_PATHS = ("/docs", "/docs/oauth2-redirect", "/openapi.json")


def security_headers(*, hsts: bool, path: str) -> list[tuple[bytes, bytes]]:
    headers = [
        (b"x-content-type-options", b"nosniff"),
        (b"x-frame-options", b"DENY"),
        (b"referrer-policy", b"no-referrer"),
        (b"cross-origin-opener-policy", b"same-origin"),
        (b"cross-origin-resource-policy", b"same-site"),
        (b"permissions-policy", b"camera=(), microphone=(), geolocation=(), payment=()"),
    ]
    if path not in _DOCS_PATHS:
        headers.append((b"content-security-policy", API_CSP.encode()))
    if hsts:
        headers.append((b"strict-transport-security", b"max-age=31536000; includeSubDomains"))
    return headers


class SecurityHeadersMiddleware:
    """Adds the API's security headers to every response, and `Cache-Control: no-store` unless the
    endpoint chose a cache policy itself (responses carry tenant data)."""

    def __init__(self, app: ASGIApp, *, hsts: bool) -> None:
        self.app = app
        self.hsts = hsts

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        extra = security_headers(hsts=self.hsts, path=scope.get("path", ""))

        async def send_with_headers(message: Message) -> None:
            if message["type"] == "http.response.start":
                headers = message.setdefault("headers", [])
                present = {bytes(k).lower() for k, _ in headers}
                headers.extend((k, v) for k, v in extra if k not in present)
                if b"cache-control" not in present:
                    headers.append((b"cache-control", b"no-store"))
            await send(message)

        await self.app(scope, receive, send_with_headers)


# ---------------------------------------------------------------- body size limits


@dataclass(frozen=True)
class BodyLimit:
    """Requests whose method is in `methods` and whose path matches `pattern` may carry at most
    `max_bytes`. The first matching rule wins; otherwise the default applies."""

    pattern: re.Pattern[str]
    max_bytes: int
    methods: frozenset[str] = frozenset({"POST", "PUT", "PATCH"})

    @classmethod
    def of(cls, regex: str, max_bytes: int, methods: Iterable[str] = ("POST",)) -> BodyLimit:
        return cls(re.compile(regex), max_bytes, frozenset(methods))


def limit_for(rules: Sequence[BodyLimit], default: int, method: str, path: str) -> int:
    for rule in rules:
        if method in rule.methods and rule.pattern.fullmatch(path):
            return rule.max_bytes
    return default


class BodyTooLargeError(PayloadTooLargeError):
    pass


class BodySizeLimitMiddleware:
    """Refuses a request body over its route's limit: from `Content-Length` before reading, and
    while streaming when there is none (chunked), so an oversized body is never buffered whole.
    Multipart parsing happens before an endpoint runs, so per-endpoint caps alone are too late."""

    def __init__(self, app: ASGIApp, *, default_max_bytes: int, rules: Sequence[BodyLimit]) -> None:
        self.app = app
        self.default = default_max_bytes
        self.rules = tuple(rules)

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        limit = limit_for(self.rules, self.default, scope["method"], scope["path"])
        detail = f"The request body is larger than {_human(limit)}."
        declared = _header(scope, b"content-length")
        if declared is not None:
            try:
                size = int(declared)
            except ValueError:
                size = -1
            if size < 0 or size > limit:
                await send_problem(scope, send, 413, ErrorClass.PAYLOAD_TOO_LARGE, detail)
                return

        received = 0
        started = False

        async def capped_receive() -> Message:
            nonlocal received
            message = await receive()
            if message["type"] == "http.request":
                received += len(message.get("body", b""))
                if received > limit:
                    raise BodyTooLargeError(detail, context={"limit": limit})
            return message

        async def tracking_send(message: Message) -> None:
            nonlocal started
            if message["type"] == "http.response.start":
                started = True
            await send(message)

        try:
            await self.app(scope, capped_receive, tracking_send)
        except BodyTooLargeError:
            if started:
                raise
            await send_problem(scope, send, 413, ErrorClass.PAYLOAD_TOO_LARGE, detail)


def _human(n: int) -> str:
    if n >= 2**20:
        return f"{n / 2**20:.0f} MB"
    return f"{max(1, n // 1024)} KB"


# ---------------------------------------------------------------- strict content types

_JSON = re.compile(r"^application/(?:[a-z0-9.+-]+\+)?json$")
_BODY_METHODS = frozenset({"POST", "PUT", "PATCH", "DELETE"})


def content_type_allowed(content_type: str | None, *, allow_multipart: bool) -> bool:
    if content_type is None:
        return False
    media = content_type.split(";", 1)[0].strip().lower()
    if _JSON.fullmatch(media):
        return True
    return allow_multipart and media in ("multipart/form-data", "application/x-www-form-urlencoded")


class StrictContentTypeMiddleware:
    """A request that carries a body must declare JSON (`application/json`, `application/*+json`)
    or, on upload routes only, a form (`multipart/form-data`, `application/x-www-form-urlencoded`);
    anything else is 415. Stops form posts and
    `text/plain` bodies (CSRF-style simple requests) from reaching JSON endpoints."""

    def __init__(
        self,
        app: ASGIApp,
        *,
        multipart_paths: Sequence[re.Pattern[str]],
        exempt_paths: Sequence[re.Pattern[str]] = (),
    ) -> None:
        self.app = app
        self.multipart_paths = tuple(multipart_paths)
        # Signed provider webhooks: the signature covers the raw body whatever its declared type,
        # and refusing a delivery over a header would lose it.
        self.exempt_paths = tuple(exempt_paths)

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http" or scope["method"] not in _BODY_METHODS:
            await self.app(scope, receive, send)
            return
        length = _header(scope, b"content-length")
        has_body = _header(scope, b"transfer-encoding") is not None or (
            length is not None and length.strip() not in ("", "0")
        )
        if has_body and not any(p.fullmatch(scope["path"]) for p in self.exempt_paths):
            path = scope["path"]
            multipart = any(p.fullmatch(path) for p in self.multipart_paths)
            if not content_type_allowed(_header(scope, b"content-type"), allow_multipart=multipart):
                await send_problem(
                    scope,
                    send,
                    415,
                    ErrorClass.UNSUPPORTED_MEDIA_TYPE,
                    "Send the request body as application/json."
                    + (" Files go as multipart/form-data." if multipart else ""),
                )
                return
        await self.app(scope, receive, send)


# ---------------------------------------------------------------- CORS per environment

CORS_METHODS = ("GET", "POST", "PUT", "PATCH", "DELETE")
CORS_HEADERS = (
    "authorization",
    "content-type",
    "if-match",
    "if-none-match",
    "idempotency-key",
    "last-event-id",
    "x-request-id",
    "x-portal-workspace",
)
CORS_EXPOSE = ("x-request-id", "etag", "retry-after", "location")


def cors_origins(origins: Sequence[str], *, strict: bool) -> list[str]:
    """The allowed browser origins. Outside development/test (`strict`) every origin must be an
    exact `https://` origin: no wildcard, no plain http, no path."""
    cleaned = [o.rstrip("/") for o in origins]
    if strict:
        for origin in cleaned:
            if origin == "*" or not re.fullmatch(r"https://[a-z0-9.-]+(?::\d{1,5})?", origin):
                from app.core.exceptions import ConfigError

                raise ConfigError(f"CORS origin not allowed outside development: {origin!r}")
    return cleaned

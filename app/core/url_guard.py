"""Outbound URL guard for connections to other systems (ADR 0268, SSRF). Pure.

Every outbound URL an AG4 table stores (partner MCP servers, a party's AI system address, the
address its card names) passes `check_outbound_url`. DNS resolution is injected: model and schema
validators call it without a resolver (syntax and IP literals only); clients call it with one at
connect time, and must then connect to an address they checked (pinning against DNS rebinding,
ADR 0268). The address rules are `webhook_delivery.is_public_address`, shared with webhooks.
"""

from __future__ import annotations

import ipaddress
from collections.abc import Callable, Iterable
from typing import Final, Literal
from urllib.parse import urlsplit

from app.core.webhook_delivery import is_public_address

UnsafeUrlCode = Literal["invalid", "scheme", "credentials", "private", "unresolved"]

# host -> the IP address strings it resolves to.
Resolver = Callable[[str], Iterable[str]]

_BLOCKED_HOSTS: Final = frozenset(
    {"localhost", "localhost.localdomain", "metadata.google.internal"}
)
_BLOCKED_SUFFIXES: Final = (".localhost", ".local", ".internal")


class UnsafeUrlError(ValueError):
    """The URL may not be called. `code` says why: `invalid` (not a URL with a host and a valid
    port), `scheme` (not https), `credentials` (userinfo in the URL), `private` (an internal host
    or address) or `unresolved` (the resolver returned no address)."""

    def __init__(self, code: UnsafeUrlCode) -> None:
        super().__init__(code)
        self.code: UnsafeUrlCode = code


def _is_ip_literal(host: str) -> bool:
    try:
        ipaddress.ip_address(host)
    except ValueError:
        return False
    return True


def check_outbound_url(
    url: str, *, resolve: Resolver | None = None, allow_private: bool = False
) -> str:
    """The stripped URL if it is safe to call.

    https only (http only with `allow_private`, for development and tests); no userinfo; a valid
    port; the host is not localhost, `*.localhost`, `*.local`, `*.internal` or
    `metadata.google.internal`; an IP-literal host must be public. When `resolve` is given, the
    host must resolve to at least one address (`unresolved`) and every address must be public
    (`private`)."""
    stripped = url.strip()
    try:
        parts = urlsplit(stripped)
    except ValueError as exc:
        raise UnsafeUrlError("invalid") from exc
    if parts.scheme not in ("https", "http"):
        raise UnsafeUrlError("scheme")
    if parts.scheme == "http" and not allow_private:
        raise UnsafeUrlError("scheme")
    if not parts.hostname:
        raise UnsafeUrlError("invalid")
    if parts.username is not None or parts.password is not None:
        raise UnsafeUrlError("credentials")
    try:
        parts.port  # noqa: B018 - raises on an invalid port
    except ValueError as exc:
        raise UnsafeUrlError("invalid") from exc

    host = parts.hostname.lower().rstrip(".")
    literal = _is_ip_literal(host)
    if not allow_private:
        if host in _BLOCKED_HOSTS or host.endswith(_BLOCKED_SUFFIXES):
            raise UnsafeUrlError("private")
        if literal and not is_public_address(host):
            raise UnsafeUrlError("private")
    if resolve is not None and not literal:
        addresses = list(resolve(host))
        if not addresses:
            raise UnsafeUrlError("unresolved")
        if not allow_private and not all(is_public_address(a) for a in addresses):
            raise UnsafeUrlError("private")
    return stripped

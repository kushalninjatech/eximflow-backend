"""Outbound URL guard for connections to other systems (ADR 0268, SSRF). Pure.

Every outbound URL an AG4 table stores (partner MCP servers, a party's AI system address, the
address its card names) passes this guard. DNS resolution is injected:

- validators call `check_outbound_url` without a resolver (syntax, host and IP literals only);
- clients call `resolve_outbound_url` at connect time. It returns the exact addresses it checked,
  and the client connects to one of those (pinning against DNS rebinding), sending the original
  host as Host and TLS SNI. A client never resolves the name again itself (ADR 0268).

The host is normalised the way HTTP clients do before it is judged: IDNA (UTS-46) mapping, so
`ⓛocalhost` and `localhost。` are `localhost`, and a trailing dot is dropped. Hosts an HTTP client
or resolver could read as an IPv4 address in shorthand (`127.1`, `2130706433`, `0x7f.1`,
`017700000001`) are refused, and so are single-label names (`metadata`), which resolve through
search domains to internal hosts. The address rules are `webhook_delivery.is_public_address`,
shared with webhooks.
"""

from __future__ import annotations

import ipaddress
import re
from collections.abc import Callable, Iterable
from typing import Final, Literal
from urllib.parse import SplitResult, urlsplit

import idna

from app.core.webhook_delivery import is_public_address

UnsafeUrlCode = Literal["invalid", "scheme", "credentials", "private", "unresolved"]
IPAddress = ipaddress.IPv4Address | ipaddress.IPv6Address

# host -> the IP address strings it resolves to.
Resolver = Callable[[str], Iterable[str]]

_BLOCKED_HOSTS: Final = frozenset(
    {"localhost", "localhost.localdomain", "metadata.google.internal"}
)
_BLOCKED_SUFFIXES: Final = (".localhost", ".local", ".internal")
# A label an IPv4 parser (inet_aton, the WHATWG URL parser) reads as a number: decimal, octal
# (leading 0) or hex (0x). A host whose last label is numeric is an IPv4 address to such parsers.
_NUMERIC_LABEL: Final = re.compile(r"^(?:0x[0-9a-f]*|[0-9]+)$")


class UnsafeUrlError(ValueError):
    """The URL may not be called. `code` says why: `invalid` (not a URL with a valid host and
    port, or a host written as an IPv4 shorthand), `scheme` (not https), `credentials` (userinfo
    in the URL), `private` (an internal host or address) or `unresolved` (the resolver returned
    no address)."""

    def __init__(self, code: UnsafeUrlCode) -> None:
        super().__init__(code)
        self.code: UnsafeUrlCode = code


def _ip_literal(host: str) -> IPAddress | None:
    try:
        return ipaddress.ip_address(host)
    except ValueError:
        return None


def _normalised_host(hostname: str) -> str:
    """The host as an HTTP client sends it: IDNA (UTS-46) A-labels, lower case, no trailing dot."""
    try:
        host = idna.encode(hostname, uts46=True).decode("ascii")
    except (idna.IDNAError, UnicodeError) as exc:
        raise UnsafeUrlError("invalid") from exc
    host = host.rstrip(".")
    if not host:
        raise UnsafeUrlError("invalid")
    return host


def _split(url: str, *, allow_private: bool) -> tuple[str, str, IPAddress | None]:
    """The stripped URL, its normalised host and the host's address when it is an IP literal.
    Refuses everything that doesn't need DNS to judge."""
    stripped = url.strip()
    try:
        parts: SplitResult = urlsplit(stripped)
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

    literal = _ip_literal(parts.hostname)
    if literal is not None:
        if not allow_private and not is_public_address(str(literal)):
            raise UnsafeUrlError("private")
        return stripped, str(literal), literal

    host = _normalised_host(parts.hostname)
    literal = _ip_literal(host)
    if literal is not None:
        # A full-width or otherwise disguised IP literal: judged like one.
        if not allow_private and not is_public_address(str(literal)):
            raise UnsafeUrlError("private")
        return stripped, host, literal
    if allow_private:
        return stripped, host, None
    labels = host.split(".")
    if _NUMERIC_LABEL.fullmatch(labels[-1]):
        # 127.1, 2130706433, 0x7f.1, 017700000001: an IPv4 address to inet_aton and browsers.
        raise UnsafeUrlError("invalid")
    if len(labels) < 2 or host in _BLOCKED_HOSTS or host.endswith(_BLOCKED_SUFFIXES):
        raise UnsafeUrlError("private")
    return stripped, host, None


def resolve_outbound_url(
    url: str, *, resolver: Resolver, allow_private: bool = False
) -> tuple[str, tuple[IPAddress, ...]]:
    """The stripped URL and the exact addresses checked for it, for a client about to connect.

    Every rule of `check_outbound_url` applies; then the host (normalised) is resolved once with
    `resolver`, there must be at least one address (`unresolved`) and every address must be
    public (`private`). An IP-literal host is not resolved: its own address is returned. The
    client must connect to one of the returned addresses, sending the original host as Host and
    SNI, and must not resolve the name again (DNS rebinding)."""
    stripped, host, literal = _split(url, allow_private=allow_private)
    if literal is not None:
        return stripped, (literal,)
    addresses: list[IPAddress] = []
    for raw in resolver(host):
        address = _ip_literal(raw)
        if address is None or (not allow_private and not is_public_address(raw)):
            raise UnsafeUrlError("private")
        if address not in addresses:
            addresses.append(address)
    if not addresses:
        raise UnsafeUrlError("unresolved")
    return stripped, tuple(addresses)


def check_outbound_url(
    url: str, *, resolve: Resolver | None = None, allow_private: bool = False
) -> str:
    """The stripped URL if it is safe to call.

    https only (http only with `allow_private`, for development and tests); no userinfo; a valid
    port; the host, normalised (IDNA UTS-46, no trailing dot), is not localhost, `*.localhost`,
    `*.local`, `*.internal`, `metadata.google.internal`, a single label or an IPv4 shorthand; an
    IP-literal host must be public. With `resolve`, it also runs `resolve_outbound_url`; a client
    that will connect uses that instead, to pin the addresses it checked."""
    if resolve is not None:
        return resolve_outbound_url(url, resolver=resolve, allow_private=allow_private)[0]
    return _split(url, allow_private=allow_private)[0]

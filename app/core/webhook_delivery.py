"""Outbound webhook URL safety and signing (ADR 0147). Pure.

Signing follows the Standard Webhooks scheme (the one we already verify inbound for Clerk/Svix and
Composio, `app/core/webhook_signing.py`, checked against their docs on 2026-12-01):

- headers `webhook-id` (the event id: the same on every retry and redelivery, so receivers can
  dedupe), `webhook-timestamp` (Unix seconds of this attempt) and `webhook-signature`;
- signed content `{webhook-id}.{webhook-timestamp}.{raw body}`, HMAC-SHA256 with the secret's
  key bytes (the base64 part after `whsec_`), sent as `v1,<base64>`; during a secret rotation one
  `v1,` entry per valid secret, space separated.

Receivers verify with any Standard Webhooks library or `verify_delivery` below: recompute the
signature over the raw body, compare in constant time, and refuse timestamps older than 5 minutes.
"""

from __future__ import annotations

import base64
import ipaddress
import json
import secrets
from collections.abc import Iterable, Mapping
from datetime import datetime
from typing import Any
from urllib.parse import urlsplit

from app.core.platform_constants import WEBHOOK_SECRET_PREFIX
from app.core.webhook_signing import SignedWebhook, sign, svix_key, verify

USER_AGENT = "EximFlow-Webhooks/1"
TOLERANCE_S = 300


class UnsafeWebhookUrlError(ValueError):
    """`code`: scheme, credentials, private, invalid."""

    def __init__(self, code: str) -> None:
        super().__init__(code)
        self.code = code


def new_secret() -> str:
    """`whsec_` + base64 of 32 random bytes (Standard Webhooks secret format)."""
    return WEBHOOK_SECRET_PREFIX + base64.b64encode(secrets.token_bytes(32)).decode("ascii")


def secret_hint(secret: str) -> str:
    return f"{WEBHOOK_SECRET_PREFIX}…{secret[-4:]}"


def body_bytes(payload: Mapping[str, Any]) -> bytes:
    """The exact bytes sent (and signed): compact, sorted keys, UTF-8. Every attempt of a
    delivery sends the same bytes."""
    return json.dumps(payload, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode()


def signature_header(secrets_: Iterable[str], message_id: str, timestamp: str, body: bytes) -> str:
    return " ".join(f"v1,{sign(svix_key(s), message_id, timestamp, body)}" for s in secrets_)


def delivery_headers(
    *, secrets_: Iterable[str], message_id: str, sent_at: datetime, body: bytes
) -> dict[str, str]:
    timestamp = str(int(sent_at.timestamp()))
    return {
        "content-type": "application/json",
        "user-agent": USER_AGENT,
        "webhook-id": message_id,
        "webhook-timestamp": timestamp,
        "webhook-signature": signature_header(secrets_, message_id, timestamp, body),
    }


def verify_delivery(*, secret: str, headers: Mapping[str, str], body: bytes, now: datetime) -> None:
    """What a receiver does (and what our tests do): raises `WebhookSignatureError` unless the
    delivery is genuine and fresh."""
    lowered = {k.lower(): v for k, v in headers.items()}
    verify(
        SignedWebhook(
            message_id=lowered.get("webhook-id", ""),
            timestamp=lowered.get("webhook-timestamp", ""),
            signature=lowered.get("webhook-signature", ""),
            body=body,
        ),
        key=svix_key(secret),
        now=now,
        tolerance_s=TOLERANCE_S,
    )


# ---------------------------------------------------------------- URL safety (SSRF)

_BLOCKED_HOSTS = frozenset({"localhost", "localhost.localdomain", "metadata.google.internal"})


def is_public_address(address: str) -> bool:
    """False for loopback, private, link-local (cloud metadata), CGNAT, multicast, reserved and
    unspecified addresses, in IPv4 and IPv6 (IPv4-mapped included)."""
    try:
        ip = ipaddress.ip_address(address)
    except ValueError:
        return False
    if isinstance(ip, ipaddress.IPv6Address) and ip.ipv4_mapped is not None:
        ip = ip.ipv4_mapped
    if ip in ipaddress.ip_network("100.64.0.0/10"):
        return False
    return ip.is_global and not (
        ip.is_private
        or ip.is_loopback
        or ip.is_link_local
        or ip.is_multicast
        or ip.is_reserved
        or ip.is_unspecified
    )


def check_url(url: str, *, allow_private: bool) -> str:
    """The URL a subscription may point at: https (http only when private targets are allowed,
    in development and tests), no credentials, and a host that isn't obviously internal. DNS is
    checked again at every send (`is_public_address` on the resolved addresses)."""
    try:
        parts = urlsplit(url.strip())
    except ValueError as exc:
        raise UnsafeWebhookUrlError("invalid") from exc
    if parts.scheme not in ("https", "http") or not parts.hostname:
        raise UnsafeWebhookUrlError("invalid" if parts.scheme in ("https", "http") else "scheme")
    if parts.scheme == "http" and not allow_private:
        raise UnsafeWebhookUrlError("scheme")
    if parts.username or parts.password:
        raise UnsafeWebhookUrlError("credentials")
    try:
        parts.port  # noqa: B018 - raises on an invalid port
    except ValueError as exc:
        raise UnsafeWebhookUrlError("invalid") from exc
    host = parts.hostname.lower().rstrip(".")
    if allow_private:
        return url.strip()
    if host in _BLOCKED_HOSTS or host.endswith((".localhost", ".internal", ".local")):
        raise UnsafeWebhookUrlError("private")
    try:
        ipaddress.ip_address(host)
    except ValueError:
        return url.strip()
    if not is_public_address(host):
        raise UnsafeWebhookUrlError("private")
    return url.strip()

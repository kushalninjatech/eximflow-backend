"""Signed-webhook verification shared by Composio and Clerk (Svix). Pure, no I/O.

Both use the "Standard Webhooks" scheme, verified against their docs on 2026-12-01:

- signed content is ``{message id}.{timestamp}.{raw body}``;
- the signature is base64(HMAC-SHA256(key, signed content)), sent as one or more space-separated
  ``v1,<base64>`` entries;
- the timestamp is Unix seconds and must be within a tolerance of now (replay protection).

They differ only in the key: Composio uses the secret's UTF-8 bytes (composio 0.34.0,
`Triggers._verify_webhook_signature`); Svix/Clerk uses the base64 part after ``whsec_``
(https://docs.svix.com/receiving/verifying-payloads/how-manual).
"""

from __future__ import annotations

import base64
import binascii
import hashlib
import hmac
from dataclasses import dataclass
from datetime import datetime


class WebhookSignatureError(ValueError):
    """The request is not a genuine, fresh webhook. Callers answer 401 and log the reason."""


@dataclass(frozen=True, slots=True)
class SignedWebhook:
    message_id: str
    timestamp: str
    signature: str
    body: bytes


def composio_key(secret: str) -> bytes:
    return secret.encode("utf-8")


def svix_key(secret: str) -> bytes:
    raw = secret.removeprefix("whsec_")
    try:
        return base64.b64decode(raw, validate=True)
    except (binascii.Error, ValueError) as exc:
        raise WebhookSignatureError("webhook secret is not base64") from exc


def sign(key: bytes, message_id: str, timestamp: str, body: bytes) -> str:
    """The base64 signature for one message (used by tests and fakes to build valid requests)."""
    content = f"{message_id}.{timestamp}.".encode() + body
    return base64.b64encode(hmac.new(key, content, hashlib.sha256).digest()).decode()


def verify(
    hook: SignedWebhook, *, key: bytes, now: datetime, tolerance_s: int, max_future_s: int = 300
) -> None:
    """Raise `WebhookSignatureError` unless `hook` is signed with `key` and fresh."""
    if not key:
        raise WebhookSignatureError("no webhook secret configured")
    if not (hook.message_id and hook.timestamp and hook.signature):
        raise WebhookSignatureError("missing webhook headers")
    try:
        sent = int(hook.timestamp)
    except ValueError as exc:
        raise WebhookSignatureError("timestamp is not a number") from exc
    age = int(now.timestamp()) - sent
    if age > tolerance_s:
        raise WebhookSignatureError("timestamp too old")
    if -age > max_future_s:
        raise WebhookSignatureError("timestamp too far in the future")
    expected = sign(key, hook.message_id, hook.timestamp, hook.body)
    candidates = [
        part.split(",", 1)[1]
        for part in hook.signature.split()
        if part.startswith("v1,") and "," in part
    ]
    if not candidates:
        raise WebhookSignatureError("no v1 signature")
    if not any(hmac.compare_digest(c.encode(), expected.encode()) for c in candidates):
        raise WebhookSignatureError("signature mismatch")

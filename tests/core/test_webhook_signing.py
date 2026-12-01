"""Standard-webhooks signature verification (Composio and Clerk/Svix)."""

from __future__ import annotations

import base64
from datetime import UTC, datetime, timedelta

import pytest

from app.core.webhook_signing import (
    SignedWebhook,
    WebhookSignatureError,
    composio_key,
    sign,
    svix_key,
    verify,
)

NOW = datetime(2026, 12, 1, 12, 0, tzinfo=UTC)
BODY = b'{"type":"composio.trigger.message","data":{"message_id":"m1"}}'
KEY = composio_key("whsec-composio-test-secret")


def hook(
    *,
    body: bytes = BODY,
    at: datetime = NOW,
    key: bytes = KEY,
    msg_id: str = "msg_1",
    signature: str | None = None,
) -> SignedWebhook:
    ts = str(int(at.timestamp()))
    sig = signature if signature is not None else "v1," + sign(key, msg_id, ts, body)
    return SignedWebhook(message_id=msg_id, timestamp=ts, signature=sig, body=body)


def check(h: SignedWebhook, key: bytes = KEY, tolerance: int = 300) -> None:
    verify(h, key=key, now=NOW, tolerance_s=tolerance)


def test_valid_signature_passes() -> None:
    check(hook())


def test_one_of_several_signatures_may_match() -> None:
    good = hook().signature
    check(hook(signature=f"v1,AAAA {good} v2,zzz"))


@pytest.mark.parametrize(
    ("mutate", "reason"),
    [
        (
            lambda h: SignedWebhook(h.message_id, h.timestamp, h.signature, h.body + b" "),
            "mismatch",
        ),
        (lambda h: SignedWebhook("msg_2", h.timestamp, h.signature, h.body), "mismatch"),
        (lambda h: SignedWebhook(h.message_id, h.timestamp, "v1,bm9wZQ==", h.body), "mismatch"),
        (lambda h: SignedWebhook(h.message_id, h.timestamp, h.signature[3:], h.body), "no v1"),
        (lambda h: SignedWebhook(h.message_id, h.timestamp, "", h.body), "missing"),
        (lambda h: SignedWebhook("", h.timestamp, h.signature, h.body), "missing"),
        (lambda h: SignedWebhook(h.message_id, "abc", h.signature, h.body), "not a number"),
    ],
)
def test_invalid_requests_are_rejected(mutate: object, reason: str) -> None:
    with pytest.raises(WebhookSignatureError, match=reason):
        check(mutate(hook()))  # type: ignore[operator]


def test_signature_from_another_secret_is_rejected() -> None:
    with pytest.raises(WebhookSignatureError, match="mismatch"):
        check(hook(key=composio_key("another-secret")))


def test_expired_timestamp_is_rejected_even_with_a_valid_signature() -> None:
    with pytest.raises(WebhookSignatureError, match="too old"):
        check(hook(at=NOW - timedelta(seconds=301)))


def test_timestamp_at_the_tolerance_edge_passes() -> None:
    check(hook(at=NOW - timedelta(seconds=300)))


def test_future_timestamp_is_rejected() -> None:
    with pytest.raises(WebhookSignatureError, match="future"):
        check(hook(at=NOW + timedelta(minutes=10)))


def test_empty_key_is_rejected() -> None:
    with pytest.raises(WebhookSignatureError, match="no webhook secret"):
        check(hook(), key=b"")


def test_svix_key_decodes_the_base64_part_after_whsec() -> None:
    raw = b"0123456789abcdef0123456789abcdef"
    secret = "whsec_" + base64.b64encode(raw).decode()
    assert svix_key(secret) == raw
    check(hook(key=raw), key=svix_key(secret))


def test_svix_key_rejects_non_base64() -> None:
    with pytest.raises(WebhookSignatureError):
        svix_key("whsec_not*base64!")


def test_composio_key_is_the_utf8_secret() -> None:
    assert composio_key("abc") == b"abc"

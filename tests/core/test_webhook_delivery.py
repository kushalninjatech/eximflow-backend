"""Outbound webhook signing and URL safety (ADR 0147). The signature is checked here against an
independent implementation of the Standard Webhooks scheme, so a receiver using any library
for it accepts our deliveries."""

from __future__ import annotations

import base64
import hashlib
import hmac
from datetime import UTC, datetime, timedelta

import pytest

from app.core.webhook_delivery import (
    UnsafeWebhookUrlError,
    body_bytes,
    check_url,
    delivery_headers,
    is_public_address,
    new_secret,
    secret_hint,
    verify_delivery,
)
from app.core.webhook_signing import WebhookSignatureError

NOW = datetime(2026, 12, 2, 10, 0, tzinfo=UTC)


def _standard_webhooks_signature(secret: str, msg_id: str, ts: str, body: bytes) -> str:
    key = base64.b64decode(secret.removeprefix("whsec_"))
    mac = hmac.new(key, f"{msg_id}.{ts}.".encode() + body, hashlib.sha256).digest()
    return "v1," + base64.b64encode(mac).decode()


def test_new_secrets_are_standard_webhook_secrets() -> None:
    secret = new_secret()
    assert secret.startswith("whsec_")
    assert len(base64.b64decode(secret.removeprefix("whsec_"))) == 32
    assert new_secret() != secret
    assert secret_hint(secret) == f"whsec_…{secret[-4:]}"


def test_headers_carry_an_independently_verifiable_signature() -> None:
    secret = new_secret()
    body = body_bytes({"type": "shipment.track_changed", "data": {"to": "sailed"}})
    headers = delivery_headers(secrets_=[secret], message_id="evt_1", sent_at=NOW, body=body)
    assert headers["webhook-id"] == "evt_1"
    assert headers["webhook-timestamp"] == str(int(NOW.timestamp()))
    assert headers["content-type"] == "application/json"
    expected = _standard_webhooks_signature(secret, "evt_1", headers["webhook-timestamp"], body)
    assert headers["webhook-signature"] == expected
    verify_delivery(secret=secret, headers=headers, body=body, now=NOW)


def test_rotation_signs_with_both_secrets_and_either_verifies() -> None:
    old, new = new_secret(), new_secret()
    body = body_bytes({"a": 1})
    headers = delivery_headers(secrets_=[new, old], message_id="m", sent_at=NOW, body=body)
    assert len(headers["webhook-signature"].split()) == 2
    verify_delivery(secret=new, headers=headers, body=body, now=NOW)
    verify_delivery(secret=old, headers=headers, body=body, now=NOW)


def test_a_changed_body_wrong_secret_or_stale_timestamp_is_refused() -> None:
    secret = new_secret()
    body = body_bytes({"amount": "10"})
    headers = delivery_headers(secrets_=[secret], message_id="m", sent_at=NOW, body=body)
    with pytest.raises(WebhookSignatureError):
        verify_delivery(secret=secret, headers=headers, body=body_bytes({"amount": "11"}), now=NOW)
    with pytest.raises(WebhookSignatureError):
        verify_delivery(secret=new_secret(), headers=headers, body=body, now=NOW)
    with pytest.raises(WebhookSignatureError):
        verify_delivery(secret=secret, headers=headers, body=body, now=NOW + timedelta(minutes=6))
    with pytest.raises(WebhookSignatureError):
        verify_delivery(
            secret=secret, headers={**headers, "webhook-id": "other"}, body=body, now=NOW
        )


def test_body_bytes_are_deterministic() -> None:
    a = body_bytes({"b": 1, "a": {"y": 2, "x": "é"}})
    b = body_bytes({"a": {"x": "é", "y": 2}, "b": 1})
    assert a == b == '{"a":{"x":"é","y":2},"b":1}'.encode()


@pytest.mark.parametrize(
    ("address", "public"),
    [
        ("93.184.216.34", True),
        ("2606:2800:220:1:248:1893:25c8:1946", True),
        ("127.0.0.1", False),
        ("10.1.2.3", False),
        ("172.16.0.1", False),
        ("192.168.1.1", False),
        ("169.254.169.254", False),
        ("100.64.0.1", False),
        ("0.0.0.0", False),  # noqa: S104 - an address under test, nothing binds to it
        ("224.0.0.1", False),
        ("::1", False),
        ("fe80::1", False),
        ("fc00::1", False),
        ("::ffff:127.0.0.1", False),
        ("::ffff:10.0.0.1", False),
        ("not-an-address", False),
    ],
)
def test_is_public_address(address: str, public: bool) -> None:
    assert is_public_address(address) is public


@pytest.mark.parametrize(
    ("url", "code"),
    [
        ("http://hooks.example.com/x", "scheme"),
        ("ftp://hooks.example.com/x", "scheme"),
        ("https://user:pw@hooks.example.com/x", "credentials"),
        ("https://localhost/x", "private"),
        ("https://api.localhost/x", "private"),
        ("https://db.internal/x", "private"),
        ("https://127.0.0.1/x", "private"),
        ("https://169.254.169.254/latest/meta-data", "private"),
        ("https://[::1]/x", "private"),
        ("https:///nohost", "invalid"),
        ("https://hooks.example.com:99999/x", "invalid"),
    ],
)
def test_unsafe_urls_are_refused(url: str, code: str) -> None:
    with pytest.raises(UnsafeWebhookUrlError) as exc:
        check_url(url, allow_private=False)
    assert exc.value.code == code


def test_public_https_urls_pass_and_private_ones_pass_only_when_allowed() -> None:
    assert check_url(" https://hooks.example.com/eximflow ", allow_private=False) == (
        "https://hooks.example.com/eximflow"
    )
    assert check_url("https://93.184.216.34:8443/x", allow_private=False)
    assert check_url("http://127.0.0.1:8080/hook", allow_private=True)

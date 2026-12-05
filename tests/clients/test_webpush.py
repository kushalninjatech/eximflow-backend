"""The web push client: real VAPID signing and aes128gcm encryption against a local browser key
pair (only the HTTP call is stubbed), the push service's answers mapped to retry / gone, and the
factory switching the channel off without keys (ADR 0432)."""

from __future__ import annotations

import base64
import json
from types import SimpleNamespace
from typing import Any

import http_ece
import pytest
import requests
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import ec
from pydantic import SecretStr
from pywebpush import WebPushException

from app.clients.push import webpush as webpush_module
from app.clients.push.base import PushError, PushMessage, PushTarget
from app.clients.push.factory import build_push_client
from app.clients.push.fake import FakeWebPushClient
from app.clients.push.webpush import PyWebPushClient
from app.core.config import AppEnv, Settings

pytestmark = pytest.mark.asyncio

MESSAGE = PushMessage(title="EximFlow", body="An approval is waiting", url="/notifications")


def _b64(raw: bytes) -> str:
    return base64.urlsafe_b64encode(raw).rstrip(b"=").decode()


def _b64d(text: str) -> bytes:
    return base64.urlsafe_b64decode(text + "=" * (-len(text) % 4))


class Browser:
    """A browser's side of a push subscription: the key pair and auth secret it reports."""

    def __init__(self) -> None:
        self.key = ec.generate_private_key(ec.SECP256R1())
        self.auth = b"0123456789abcdef"
        public = self.key.public_key().public_bytes(
            serialization.Encoding.X962, serialization.PublicFormat.UncompressedPoint
        )
        self.target = PushTarget(
            endpoint="https://push.example.test/send/abc", p256dh=_b64(public), auth=_b64(self.auth)
        )


def _vapid_private_key() -> SecretStr:
    key = ec.generate_private_key(ec.SECP256R1())
    return SecretStr(_b64(key.private_numbers().private_value.to_bytes(32, "big")))


def _client() -> PyWebPushClient:
    return PyWebPushClient(
        private_key=_vapid_private_key(), subject="mailto:ops@example.test", timeout_s=3
    )


async def test_the_payload_is_encrypted_for_the_browser_and_signed_with_vapid(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    browser = Browser()
    seen: dict[str, Any] = {}

    def fake_post(url: str, *, data: bytes, headers: dict[str, str], timeout: float) -> Any:
        seen.update(url=url, data=data, headers=headers, timeout=timeout)
        return SimpleNamespace(status_code=201, text="", headers={}, reason="Created")

    monkeypatch.setattr(requests, "post", fake_post)
    await _client().send(browser.target, MESSAGE, ttl_s=3600)

    assert seen["url"] == browser.target.endpoint
    headers = {k.lower(): v for k, v in seen["headers"].items()}
    assert headers["content-encoding"] == "aes128gcm"
    assert headers["ttl"] == "3600"
    assert headers["authorization"].startswith("vapid t=")
    assert seen["timeout"] == 3
    plaintext = http_ece.decrypt(
        seen["data"], private_key=browser.key, auth_secret=browser.auth, version="aes128gcm"
    )
    assert json.loads(plaintext) == {
        "title": "EximFlow",
        "body": "An approval is waiting",
        "url": "/notifications",
    }
    assert b"approval is waiting" not in seen["data"]  # the push service sees ciphertext only


def _answer(status: int | None) -> WebPushException:
    response = None if status is None else SimpleNamespace(status_code=status)
    return WebPushException(f"push failed {status}", response=response)


@pytest.mark.parametrize(
    ("status", "retryable", "gone"),
    [
        (410, False, True),
        (404, False, True),
        (429, True, False),
        (500, True, False),
        (503, True, False),
        (400, False, False),
        (401, False, False),
        (403, False, False),
        (413, False, False),
        (None, True, False),
    ],
)
async def test_the_push_services_answer_decides_retry_or_gone(
    monkeypatch: pytest.MonkeyPatch, status: int | None, retryable: bool, gone: bool
) -> None:
    def refuse(**_: Any) -> Any:
        raise _answer(status)

    monkeypatch.setattr(webpush_module, "webpush", refuse)
    with pytest.raises(PushError) as caught:
        await _client().send(Browser().target, MESSAGE, ttl_s=60)
    assert caught.value.retryable is retryable
    assert caught.value.gone is gone
    assert caught.value.status_code == status


async def test_a_connection_failure_is_retryable(monkeypatch: pytest.MonkeyPatch) -> None:
    def down(**_: Any) -> Any:
        raise requests.ConnectionError("no route")

    monkeypatch.setattr(webpush_module, "webpush", down)
    with pytest.raises(PushError) as caught:
        await _client().send(Browser().target, MESSAGE, ttl_s=60)
    assert caught.value.retryable is True
    assert caught.value.gone is False


async def test_the_fake_records_sends_and_scripts_failures() -> None:
    fake = FakeWebPushClient(fail_next=[PushError("gone", retryable=False, gone=True)])
    target = Browser().target
    with pytest.raises(PushError):
        await fake.send(target, MESSAGE, ttl_s=1)
    await fake.send(target, MESSAGE, ttl_s=1)
    assert fake.sent == [(target, MESSAGE)]


def _settings(**kw: Any) -> Settings:
    return Settings(_env_file=None, app_env=AppEnv.TEST, **kw)  # type: ignore[call-arg]


async def test_the_channel_is_off_without_vapid_keys() -> None:
    assert build_push_client(_settings()) is None
    assert _settings().web_push_enabled is False
    # Half a configuration is still off.
    assert build_push_client(_settings(web_push_vapid_public_key="pub")) is None
    assert (
        build_push_client(
            _settings(web_push_vapid_public_key="pub", web_push_vapid_private_key="priv")
        )
        is None
    )


async def test_the_channel_is_on_with_both_keys_and_a_subject() -> None:
    settings = _settings(
        web_push_vapid_public_key="pub",
        web_push_vapid_private_key="priv",
        web_push_subject="mailto:ops@example.test",
    )
    assert settings.web_push_enabled is True
    assert isinstance(build_push_client(settings), PyWebPushClient)

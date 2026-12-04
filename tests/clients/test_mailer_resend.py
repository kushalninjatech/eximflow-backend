"""Resend system mailer: the request it sends, idempotency, Reply-To, and how errors map to retries
(ADR 0452). The HTTP layer is an `httpx.MockTransport`; nothing leaves the process."""

from __future__ import annotations

import json
from collections.abc import Callable

import httpx
import pytest

from app.clients.mailer.base import MailerError, SystemEmail
from app.clients.mailer.factory import build_mailer
from app.clients.mailer.resend import ResendSystemMailer
from app.core.config import Settings
from app.core.constants import AppEnv
from app.core.exceptions import ConfigError

EMAIL = SystemEmail(to="member@example.test", subject="Shipment SHP-1 needs you", body_text="Hi")
Handler = Callable[[httpx.Request], httpx.Response]


def _settings(**kw: object) -> Settings:
    return Settings(_env_file=None, app_env=AppEnv.TEST, **kw)  # type: ignore[arg-type,call-arg]


def _mailer(
    handler: Handler, *, name: str = "EximFlow", reply_to: str | None = "hello@example.test"
) -> ResendSystemMailer:
    client = httpx.AsyncClient(
        base_url="https://resend.example.test/",
        transport=httpx.MockTransport(handler),
        headers={"Authorization": "Bearer re_test", "User-Agent": "eximflow-backend/1.0"},
    )
    return ResendSystemMailer(
        client, from_name=name, from_address="notifications@example.test", reply_to=reply_to
    )


def _ok(seen: list[httpx.Request]) -> Handler:
    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return httpx.Response(200, json={"id": "msg_1"})

    return handler


async def test_sends_one_email_with_the_display_name_and_idempotency_key() -> None:
    seen: list[httpx.Request] = []
    message_id = await _mailer(_ok(seen)).send(EMAIL, idempotency_key="outbox:42")
    assert message_id == "msg_1"
    [request] = seen
    assert request.method == "POST"
    assert request.url == "https://resend.example.test/emails"
    assert request.headers["Idempotency-Key"] == "outbox:42"
    assert request.headers["Authorization"] == "Bearer re_test"
    assert request.headers["User-Agent"] == "eximflow-backend/1.0"
    assert json.loads(request.content) == {
        "from": "EximFlow <notifications@example.test>",
        "to": ["member@example.test"],
        "subject": "Shipment SHP-1 needs you",
        "text": "Hi",
        "reply_to": "hello@example.test",
    }


async def test_html_part_and_a_per_email_reply_to() -> None:
    seen: list[httpx.Request] = []
    email = EMAIL.model_copy(update={"body_html": "<p>Hi</p>", "reply_to": "member@example.test"})
    await _mailer(_ok(seen)).send(email, idempotency_key="k")
    body = json.loads(seen[0].content)
    assert body["html"] == "<p>Hi</p>"
    assert body["text"] == "Hi"
    assert body["reply_to"] == "member@example.test"


async def test_no_reply_to_when_none_is_configured() -> None:
    seen: list[httpx.Request] = []
    await _mailer(_ok(seen), reply_to=None).send(EMAIL, idempotency_key="k")
    assert "reply_to" not in json.loads(seen[0].content)


@pytest.mark.parametrize(
    ("name", "expected"),
    [
        ("EximFlow", "EximFlow <notifications@example.test>"),
        ("EximFlow, Notifications", '"EximFlow, Notifications" <notifications@example.test>'),
        ("", "notifications@example.test"),
    ],
)
def test_sender_display_name(name: str, expected: str) -> None:
    assert _mailer(_ok([]), name=name).sender == expected


@pytest.mark.parametrize(
    ("status", "retryable"),
    [
        (429, True),
        (409, True),
        (500, True),
        (503, True),
        (400, False),
        (401, False),
        (403, False),
        (422, False),
    ],
)
async def test_errors_map_to_retryable_or_not(status: int, retryable: bool) -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(status, json={"name": "some_error", "message": "nope"})

    with pytest.raises(MailerError) as err:
        await _mailer(handler).send(EMAIL, idempotency_key="k")
    assert err.value.retryable is retryable
    assert f"resend {status}: some_error: nope" in str(err.value)


async def test_network_failure_is_retryable() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("down", request=request)

    with pytest.raises(MailerError) as err:
        await _mailer(handler).send(EMAIL, idempotency_key="k")
    assert err.value.retryable is True


async def test_an_answer_without_an_id_is_retried() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json={})

    with pytest.raises(MailerError) as err:
        await _mailer(handler).send(EMAIL, idempotency_key="k")
    assert err.value.retryable is True


def test_factory_builds_resend_from_settings_and_needs_a_key() -> None:
    mailer = build_mailer(
        _settings(mailer_provider="resend", resend_api_key="re_test", mailer_from_name="EximFlow")
    )
    assert isinstance(mailer, ResendSystemMailer)
    assert mailer.sender == "EximFlow <notifications@eximflow.online>"
    with pytest.raises(ConfigError):
        build_mailer(_settings(mailer_provider="resend", resend_api_key=""))

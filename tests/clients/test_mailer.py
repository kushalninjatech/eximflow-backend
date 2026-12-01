"""System mailer: the fake is idempotent, the outbox sender validates and maps errors."""

from __future__ import annotations

import uuid

import pytest

from app.clients.channels.base import SendError
from app.clients.mailer.base import MailerError, SystemEmail
from app.clients.mailer.factory import build_mailer
from app.clients.mailer.fake import FakeSystemMailer
from app.clients.mailer.sender import NotificationEmailSender
from app.core.config import Settings
from app.core.constants import ActorType, AppEnv
from app.core.exceptions import ConfigError
from app.core.tenancy import TenantContext

CTX = TenantContext(tenant_id=uuid.uuid4(), actor_type=ActorType.SYSTEM)
PAYLOAD = {"to": "member@example.test", "subject": "Hi", "body_text": "Body", "summary": "x"}


def _settings(**kw: object) -> Settings:
    return Settings(_env_file=None, **kw)  # type: ignore[arg-type,call-arg]


async def test_fake_mailer_sends_once_per_key() -> None:
    mailer = FakeSystemMailer()
    email = SystemEmail(to="a@example.test", subject="s", body_text="b")
    first = await mailer.send(email, idempotency_key="k")
    assert await mailer.send(email, idempotency_key="k") == first
    assert list(mailer.sent) == ["k"]


async def test_sender_delivers_through_the_mailer() -> None:
    mailer = FakeSystemMailer()
    sender = NotificationEmailSender(mailer)
    assert sender.kinds == frozenset({"notification.email"})
    result = await sender.send(CTX, "notification.email", PAYLOAD, idempotency_key="n1")
    assert result.provider_message_id == mailer.ids["n1"]
    assert mailer.sent["n1"].to == "member@example.test"


async def test_sender_refuses_a_malformed_payload_for_good() -> None:
    sender = NotificationEmailSender(FakeSystemMailer())
    with pytest.raises(SendError) as err:
        await sender.send(CTX, "notification.email", {"to": "x"}, idempotency_key="n2")
    assert err.value.retryable is False


@pytest.mark.parametrize("retryable", [True, False])
async def test_sender_maps_mailer_errors(retryable: bool) -> None:
    mailer = FakeSystemMailer(fail_next=[MailerError("down", retryable=retryable)])
    with pytest.raises(SendError) as err:
        await NotificationEmailSender(mailer).send(
            CTX, "notification.email", PAYLOAD, idempotency_key="n3"
        )
    assert err.value.retryable is retryable


def test_factory() -> None:
    assert build_mailer(_settings(app_env=AppEnv.TEST, mailer_provider="none")) is None
    assert isinstance(
        build_mailer(_settings(app_env=AppEnv.TEST, mailer_provider="fake")), FakeSystemMailer
    )
    with pytest.raises(ConfigError):
        build_mailer(_settings(app_env=AppEnv.PRODUCTION, mailer_provider="fake"))
    with pytest.raises(ConfigError):
        build_mailer(_settings(app_env=AppEnv.TEST, mailer_provider="carrier-pigeon"))

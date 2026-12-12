"""SES system mailer (#85): Stubber on a real sesv2 client, in-memory Redis stand-in."""

from __future__ import annotations

from typing import Any

import boto3
import pytest
from botocore.exceptions import ConnectTimeoutError
from botocore.stub import Stubber
from redis.exceptions import TimeoutError as RedisTimeoutError
from structlog.testing import capture_logs

from app.clients.mailer.base import MailerError, SystemEmail
from app.clients.mailer.factory import build_mailer
from app.clients.mailer.ses import SENT_TTL_SECONDS, SesSystemMailer
from app.core.config import Settings
from app.core.exceptions import ConfigError

EMAIL = SystemEmail(to="member@example.test", subject="Hello", body_text="secret body text")


class FakeRedis:
    def __init__(self) -> None:
        self.data: dict[str, str] = {}
        self.ttls: dict[str, int | None] = {}

    async def get(self, key: str) -> str | None:
        return self.data.get(key)

    async def set(self, key: str, value: str, ex: int | None = None) -> None:
        self.data[key] = value
        self.ttls[key] = ex


def _settings(**kw: Any) -> Settings:
    return Settings(_env_file=None, mailer_provider="ses", mailer_ses_region="eu-west-1", **kw)  # type: ignore[call-arg]


def _build(**kw: Any) -> tuple[SesSystemMailer, Stubber, FakeRedis]:
    client = boto3.client(
        "sesv2",
        region_name="eu-west-1",
        aws_access_key_id="x",
        aws_secret_access_key="x",
    )
    redis = FakeRedis()
    mailer = SesSystemMailer(_settings(**kw), redis=redis, client=client)  # type: ignore[arg-type]
    return mailer, Stubber(client), redis


def _expected(config_set: str | None = None) -> dict[str, Any]:
    p: dict[str, Any] = {
        "FromEmailAddress": "notifications@eximflow.online",
        "Destination": {"ToAddresses": ["member@example.test"]},
        "Content": {
            "Simple": {
                "Subject": {"Data": "Hello", "Charset": "UTF-8"},
                "Body": {"Text": {"Data": "secret body text", "Charset": "UTF-8"}},
            }
        },
    }
    if config_set:
        p["ConfigurationSetName"] = config_set
    return p


def test_factory_builds_ses_mailer(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr("app.core.redis.get_redis", lambda: FakeRedis())
    monkeypatch.setenv("AWS_DEFAULT_REGION", "eu-west-1")
    assert isinstance(build_mailer(_settings()), SesSystemMailer)
    with pytest.raises(ConfigError, match="MAILER_SES_REGION"):
        build_mailer(Settings(_env_file=None, mailer_provider="ses"))  # type: ignore[call-arg]


async def test_ac1_send_calls_ses_once_and_returns_message_id() -> None:
    mailer, stub, redis = _build(mailer_ses_configuration_set="cs1")
    stub.add_response("send_email", {"MessageId": "ses-1"}, _expected("cs1"))
    with stub:
        assert await mailer.send(EMAIL, idempotency_key="k1") == "ses-1"
        stub.assert_no_pending_responses()
    assert redis.data["mailer:sent:k1"] == "ses-1"
    assert redis.ttls["mailer:sent:k1"] == SENT_TTL_SECONDS == 7 * 24 * 3600


async def test_ac2_same_key_calls_ses_once() -> None:
    mailer, stub, _ = _build()
    stub.add_response("send_email", {"MessageId": "ses-2"}, _expected())
    with stub:
        first = await mailer.send(EMAIL, idempotency_key="k2")
        assert await mailer.send(EMAIL, idempotency_key="k2") == first == "ses-2"
        stub.assert_no_pending_responses()  # a second call would raise (no queued response)


@pytest.mark.parametrize(
    ("code", "status", "retryable"),
    [
        ("TooManyRequestsException", 429, True),
        ("LimitExceededException", 400, True),
        ("InternalFailure", 500, True),
        ("SomethingElse", 503, True),
        ("MessageRejected", 400, False),
        ("MailFromDomainNotVerifiedException", 400, False),
        ("AccountSuspendedException", 400, False),
        ("BadRequestException", 400, False),
    ],
)
async def test_ac3_error_mapping(code: str, status: int, retryable: bool) -> None:
    mailer, stub, redis = _build()
    stub.add_client_error("send_email", service_error_code=code, http_status_code=status)
    with stub, pytest.raises(MailerError) as caught:
        await mailer.send(EMAIL, idempotency_key="k3")
    assert caught.value.retryable is retryable
    assert "mailer:sent:k3" not in redis.data


async def test_ac3_timeout_is_retryable() -> None:
    mailer, _, _ = _build()

    def boom(**_: Any) -> None:
        raise ConnectTimeoutError(endpoint_url="https://email.eu-west-1.amazonaws.com")

    mailer._client.send_email = boom  # type: ignore[method-assign,assignment]
    with pytest.raises(MailerError) as caught:
        await mailer.send(EMAIL, idempotency_key="k4")
    assert caught.value.retryable is True


async def test_ac4_logs_have_no_body_or_plain_recipient() -> None:
    mailer, stub, _ = _build()
    stub.add_response("send_email", {"MessageId": "ses-5"}, _expected())
    stub.add_client_error("send_email", service_error_code="MessageRejected")
    with stub, capture_logs() as logs:
        await mailer.send(EMAIL, idempotency_key="k5")
        with pytest.raises(MailerError):
            await mailer.send(EMAIL, idempotency_key="k6")
    text = repr(logs)
    assert logs
    assert "secret body text" not in text
    assert "member@example.test" not in text
    assert "ses-5" in text


def test_ac5_fake_and_none_unchanged() -> None:
    assert build_mailer(Settings(_env_file=None, mailer_provider="none")) is None  # type: ignore[call-arg]
    assert build_mailer(Settings(_env_file=None, mailer_provider="fake")) is not None  # type: ignore[call-arg]


class _BrokenSetRedis(FakeRedis):
    async def set(self, key: str, value: str, ex: int | None = None) -> None:
        raise RedisTimeoutError("down")


class _BrokenGetRedis(FakeRedis):
    async def get(self, key: str) -> str | None:
        raise RedisTimeoutError("down")


async def test_redis_write_failure_after_send_still_returns_message_id() -> None:
    mailer, stub, _ = _build()
    mailer._redis = _BrokenSetRedis()  # type: ignore[assignment]
    stub.add_response("send_email", {"MessageId": "ses-7"}, _expected())
    with stub, capture_logs() as logs:
        assert await mailer.send(EMAIL, idempotency_key="k7") == "ses-7"
    assert any(entry["event"] == "ses_dedupe_write_failed" for entry in logs)


async def test_redis_read_failure_is_retryable_and_sends_nothing() -> None:
    mailer, stub, _ = _build()
    mailer._redis = _BrokenGetRedis()  # type: ignore[assignment]
    with stub, pytest.raises(MailerError) as caught:
        await mailer.send(EMAIL, idempotency_key="k8")
    assert caught.value.retryable is True
    stub.assert_no_pending_responses()


# --- #890 member email attachments
XLSX = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"


def _with_attachments() -> SystemEmail:
    from app.clients.mailer.base import SystemAttachment

    return EMAIL.model_copy(
        update={
            "attachments": (
                SystemAttachment(
                    file_name="order-book-2026-12-03.xlsx", mime_type=XLSX, data=b"PK\x03\x04xl"
                ),
                SystemAttachment(file_name="order-book.csv", mime_type="text/csv", data=b"a,b"),
            )
        }
    )


def _expected_with_attachments() -> dict[str, Any]:
    p = _expected()
    p["Content"]["Simple"]["Attachments"] = [
        {
            "RawContent": b"PK\x03\x04xl",
            "FileName": "order-book-2026-12-03.xlsx",
            "ContentType": XLSX,
            "ContentDisposition": "ATTACHMENT",
            "ContentTransferEncoding": "BASE64",
        },
        {
            "RawContent": b"a,b",
            "FileName": "order-book.csv",
            "ContentType": "text/csv",
            "ContentDisposition": "ATTACHMENT",
            "ContentTransferEncoding": "BASE64",
        },
    ]
    return p


async def test_attachments_ride_in_simple_content() -> None:
    mailer, stub, redis = _build()
    stub.add_response("send_email", {"MessageId": "ses-a1"}, _expected_with_attachments())
    # Without attachments the params stay exactly as before (no `Attachments` key at all).
    stub.add_response("send_email", {"MessageId": "ses-a2"}, _expected())
    with stub:
        assert await mailer.send(_with_attachments(), idempotency_key="a1") == "ses-a1"
        assert await mailer.send(EMAIL, idempotency_key="a2") == "ses-a2"
        stub.assert_no_pending_responses()
    assert redis.data["mailer:sent:a1"] == "ses-a1"


async def test_attachment_logs_have_no_file_names() -> None:
    mailer, stub, _ = _build()
    stub.add_response("send_email", {"MessageId": "ses-a3"}, _expected_with_attachments())
    stub.add_client_error("send_email", service_error_code="MessageRejected")
    with stub, capture_logs() as logs:
        await mailer.send(_with_attachments(), idempotency_key="a3")
        with pytest.raises(MailerError):
            await mailer.send(_with_attachments(), idempotency_key="a4")
    [sent] = [e for e in logs if e["event"] == "ses_sent"]
    assert sent["attachments"] == 2
    text = repr(logs)
    for secret in ("order-book", ".xlsx", ".csv", "PK", "a,b", "secret body text", "member@"):
        assert secret not in text


# --- end #890

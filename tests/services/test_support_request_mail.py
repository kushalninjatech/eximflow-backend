"""`support.email`: the sender only ever mails the configured support inbox; the factory wires it
with the mailer; the service builds the email from what the person typed plus ids."""

from __future__ import annotations

import uuid
from typing import Any

import pytest

from app.clients.channels.base import SendError
from app.clients.mailer.base import MailerError, SystemEmail
from app.clients.mailer.fake import FakeSystemMailer
from app.clients.mailer.sender import SupportEmailSender
from app.clients.messaging.factory import build_action_senders
from app.core import clock
from app.core.config import Settings
from app.core.constants import ActorType, AppEnv
from app.core.record_constants import SUPPORT_EMAIL_KIND, SupportRequestKind
from app.core.tenancy import TenantContext
from app.schemas.support_request import SupportRequestCreate
from app.services.support_request_service import SupportRequestService, reference_for

CTX = TenantContext(tenant_id=uuid.uuid4(), actor_type=ActorType.HUMAN, actor_id=uuid.uuid4())
INBOX = "support-inbox@example.test"
PAYLOAD = {"subject": "[SUP-1] Question from Acme", "body_text": "Body", "summary": "s"}


async def test_the_sender_mails_the_configured_inbox() -> None:
    mailer = FakeSystemMailer()
    sender = SupportEmailSender(mailer, INBOX)
    assert sender.kinds == frozenset({SUPPORT_EMAIL_KIND})
    result = await sender.send(CTX, SUPPORT_EMAIL_KIND, PAYLOAD, idempotency_key="k1")
    assert result.provider_message_id == mailer.ids["k1"]
    assert mailer.sent["k1"] == SystemEmail(to=INBOX, subject=PAYLOAD["subject"], body_text="Body")


async def test_replies_go_to_the_requesting_member() -> None:
    mailer = FakeSystemMailer()
    sender = SupportEmailSender(mailer, INBOX)
    await sender.send(
        CTX, SUPPORT_EMAIL_KIND, {**PAYLOAD, "reply_to": "member@example.test"}, idempotency_key="r"
    )
    assert mailer.sent["r"].to == INBOX
    assert mailer.sent["r"].reply_to == "member@example.test"


async def test_a_recipient_in_the_payload_is_never_used() -> None:
    mailer = FakeSystemMailer()
    sender = SupportEmailSender(mailer, INBOX)
    await sender.send(
        CTX, SUPPORT_EMAIL_KIND, {**PAYLOAD, "to": "victim@example.test"}, idempotency_key="k2"
    )
    assert mailer.sent["k2"].to == INBOX


@pytest.mark.parametrize("payload", [{}, {"subject": "s"}, {"body_text": "b"}, {"subject": 1}])
async def test_a_malformed_payload_is_refused_for_good(payload: dict[str, Any]) -> None:
    sender = SupportEmailSender(FakeSystemMailer(), INBOX)
    with pytest.raises(SendError) as err:
        await sender.send(CTX, SUPPORT_EMAIL_KIND, payload, idempotency_key="k3")
    assert err.value.retryable is False


class _Down:
    async def send(self, email: SystemEmail, *, idempotency_key: str) -> str:
        raise MailerError("mail is down", retryable=True)


async def test_a_mailer_failure_keeps_its_retryability() -> None:
    with pytest.raises(SendError) as err:
        await SupportEmailSender(_Down(), INBOX).send(  # type: ignore[arg-type]
            CTX, SUPPORT_EMAIL_KIND, PAYLOAD, idempotency_key="k4"
        )
    assert err.value.retryable is True


def _settings(**kw: object) -> Settings:
    return Settings(_env_file=None, app_env=AppEnv.TEST, messaging_provider="fake", **kw)  # type: ignore[arg-type,call-arg]


def test_the_factory_wires_the_sender_to_the_configured_inbox() -> None:
    senders = build_action_senders(_settings(mailer_provider="fake", support_inbox_address=INBOX))
    sender = senders[SUPPORT_EMAIL_KIND]
    assert isinstance(sender, SupportEmailSender)
    assert sender._inbox == INBOX


def test_with_no_mailer_there_is_no_support_sender() -> None:
    assert SUPPORT_EMAIL_KIND not in build_action_senders(_settings(mailer_provider="none"))


def test_the_default_inbox_is_hello() -> None:
    assert _settings().support_inbox_address == "hello@eximflow.online"


def test_the_reference_is_sup_and_eight_upper_case_hex_digits() -> None:
    assert reference_for(uuid.UUID("0123abcd-0000-4000-8000-000000000000")) == "SUP-0123ABCD"


# ---------------------------------------------------------------- the service, with in-memory fakes


class _Repo:
    def __init__(self) -> None:
        self.added: list[Any] = []

    async def add(self, obj: Any) -> Any:
        self.added.append(obj)
        return obj

    async def flush(self) -> None:
        pass

    async def refresh(self, obj: Any) -> None:
        obj.created_at = clock.now()


class _Tenants:
    def __init__(self, name: str) -> None:
        self.tenant = type("T", (), {"id": CTX.tenant_id, "name": name})()

    async def get(self, _id: uuid.UUID) -> Any:
        return self.tenant


class _Outbox:
    def __init__(self) -> None:
        self.items: list[dict[str, Any]] = []

    async def enqueue(self, **kw: Any) -> None:
        self.items.append(kw)


class _Log:
    def __init__(self) -> None:
        self.calls: list[dict[str, Any]] = []

    async def record(self, ctx: Any, **kw: Any) -> None:
        self.calls.append(kw)

    async def append(self, ctx: Any, **kw: Any) -> None:
        self.calls.append(kw)


async def test_the_service_queues_one_email_keyed_by_the_row_and_keeps_the_subject_on_one_line() -> (
    None
):
    repo, outbox = _Repo(), _Outbox()
    service = SupportRequestService(
        CTX,
        repo,  # type: ignore[arg-type]
        _Tenants("Acme\nBcc: x@evil.test"),  # type: ignore[arg-type]
        outbox,  # type: ignore[arg-type]
        _Log(),  # type: ignore[arg-type]
        _Log(),  # type: ignore[arg-type]
        member_email="member@example.test",
    )
    read = await service.create(
        SupportRequestCreate(kind=SupportRequestKind.QUESTION, message="How do I?"),
        user_agent=None,
    )
    [item] = outbox.items
    assert item["kind"] == SUPPORT_EMAIL_KIND
    assert item["idempotency_key"] == f"support-request:{read.id}"
    assert "to" not in item["payload"]
    assert item["payload"]["reply_to"] == "member@example.test"
    assert "\n" not in item["payload"]["subject"]
    assert "Page: (none)" in item["payload"]["body_text"]
    assert repo.added[0].user_agent is None

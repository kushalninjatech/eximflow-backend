"""`OperatorEmailSender` (#713, ADR 0705): sends to the payload's `to`, refuses without one."""

from __future__ import annotations

import uuid

import pytest

from app.clients.channels.base import SendError
from app.clients.mailer.base import MailerError
from app.clients.mailer.fake import FakeSystemMailer
from app.clients.mailer.sender import OperatorEmailSender
from app.core.constants import ActorType
from app.core.platform_ops_constants import PLATFORM_TENANT_ID
from app.core.tenancy import TenantContext

CTX = TenantContext(tenant_id=PLATFORM_TENANT_ID, actor_type=ActorType.SYSTEM)
OTHER = TenantContext(tenant_id=uuid.uuid4(), actor_type=ActorType.SYSTEM)
PAYLOAD = {"to": "founder@example.test", "subject": "About", "body_text": "Body", "summary": "x"}


async def test_sends_to_the_payload_address() -> None:
    mailer = FakeSystemMailer()
    sender = OperatorEmailSender(mailer)
    assert sender.kinds == frozenset({"operator.email"})
    result = await sender.send(CTX, "operator.email", PAYLOAD, idempotency_key="o1")
    assert result.provider_message_id == mailer.ids["o1"]
    assert mailer.sent["o1"].to == "founder@example.test"
    assert mailer.sent["o1"].subject == "About"


async def test_refuses_without_a_to_for_good() -> None:
    mailer = FakeSystemMailer()
    payload = {k: v for k, v in PAYLOAD.items() if k != "to"}
    with pytest.raises(SendError) as err:
        await OperatorEmailSender(mailer).send(CTX, "operator.email", payload, idempotency_key="o2")
    assert err.value.retryable is False
    assert mailer.sent == {}


@pytest.mark.parametrize("retryable", [True, False])
async def test_maps_mailer_errors(retryable: bool) -> None:
    mailer = FakeSystemMailer(fail_next=[MailerError("down", retryable=retryable)])
    with pytest.raises(SendError) as err:
        await OperatorEmailSender(mailer).send(CTX, "operator.email", PAYLOAD, idempotency_key="o3")
    assert err.value.retryable is retryable


async def test_refuses_outside_the_platform_workspace() -> None:
    mailer = FakeSystemMailer()
    with pytest.raises(SendError) as err:
        await OperatorEmailSender(mailer).send(
            OTHER, "operator.email", PAYLOAD, idempotency_key="o4"
        )
    assert err.value.retryable is False
    assert mailer.sent == {}

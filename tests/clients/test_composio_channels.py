"""Composio port: fake, factory, SDK adapter error mapping, and the outbox `MessagingSender`."""

from __future__ import annotations

import uuid
from typing import Any

import pytest

from app.clients.channels.base import (
    EMAIL_SEND,
    INTEGRATION_DISCONNECT,
    WHATSAPP_SEND,
    ConnectionTarget,
    OutboundWhatsApp,
    SendError,
)
from app.clients.channels.composio import ComposioMessagingSender, _message_id
from app.clients.composio.base import (
    AccountState,
    ComposioRejectedError,
    ComposioUnavailableError,
    ToolResult,
    Tools,
)
from app.clients.composio.fake import FakeComposioClient
from app.core.config import Settings
from app.core.constants import AppEnv
from app.core.exceptions import ConfigError
from app.core.integration_constants import IntegrationProvider
from app.core.tenancy import TenantContext

CONN = uuid.uuid4()


class Resolver:
    def __init__(self, target: ConnectionTarget | None) -> None:
        self.target = target
        self.calls: list[uuid.UUID] = []

    async def __call__(
        self, ctx: TenantContext, connection_id: uuid.UUID
    ) -> ConnectionTarget | None:
        self.calls.append(connection_id)
        return self.target


def sender(
    provider: IntegrationProvider = IntegrationProvider.GMAIL,
    *,
    active: bool = True,
    ref: str | None = None,
    composio: FakeComposioClient | None = None,
) -> tuple[ComposioMessagingSender, FakeComposioClient]:
    fake = composio or FakeComposioClient()
    target = ConnectionTarget(provider, "ca_1", active, ref)
    return ComposioMessagingSender(fake, Resolver(target)), fake


def email(**kw: Any) -> dict[str, Any]:
    body: dict[str, Any] = {
        "connection_id": str(CONN),
        "to": ["anna@rhein-chemie.example", "ops@rhein-chemie.example"],
        "cc": ["cc@meridian.example"],
        "subject": "BL draft corrections",
        "body_text": "Please correct the consignee.",
    }
    body.update(kw)
    return body


# ---------------------------------------------------------------- fake client


async def test_fake_connect_activate_trigger_delete() -> None:
    fake = FakeComposioClient()
    link = await fake.create_connect_link(user_id="t1", auth_config_id="ac_1", callback_url=None)
    assert link.redirect_url is not None
    assert (await fake.get_account(link.account_id)).status == "INITIATED"
    fake.activate(link.account_id)
    assert (await fake.get_account(link.account_id)).active
    trigger = await fake.create_trigger(
        slug="GMAIL_NEW_GMAIL_MESSAGE", account_id=link.account_id, config={}
    )
    assert fake.triggers[trigger] == ("GMAIL_NEW_GMAIL_MESSAGE", link.account_id)
    await fake.delete_account(link.account_id)
    with pytest.raises(ComposioRejectedError):
        await fake.get_account(link.account_id)
    with pytest.raises(ComposioRejectedError):
        await fake.create_trigger(slug="x", account_id="nope", config={})


def test_account_state_flags() -> None:
    assert AccountState(account_id="a", status="ACTIVE").active
    assert AccountState(account_id="a", status="EXPIRED").broken
    assert not AccountState(account_id="a", status="INITIATED").broken


# ---------------------------------------------------------------- factory


def test_factory_uses_the_fake_without_a_key_in_test(monkeypatch: pytest.MonkeyPatch) -> None:
    from app.clients.composio import factory

    monkeypatch.setattr(
        factory, "get_settings", lambda: Settings(_env_file=None, app_env=AppEnv.TEST)
    )  # type: ignore[call-arg]
    factory.get_composio.cache_clear()
    try:
        assert isinstance(factory.get_composio(), FakeComposioClient)
    finally:
        factory.get_composio.cache_clear()


def test_factory_refuses_fakes_in_production(monkeypatch: pytest.MonkeyPatch) -> None:
    from app.clients.composio import factory

    prod = Settings(_env_file=None, app_env=AppEnv.PRODUCTION, composio_provider="fake")  # type: ignore[call-arg]
    monkeypatch.setattr(factory, "get_settings", lambda: prod)
    factory.get_composio.cache_clear()
    try:
        with pytest.raises(ConfigError):
            factory.get_composio()
    finally:
        factory.get_composio.cache_clear()


def test_sdk_errors_map_to_retryable_or_permanent() -> None:
    import httpx
    from composio_client import APIConnectionError, APIStatusError, RateLimitError

    from app.clients.composio.composio import _map_error

    request = httpx.Request("POST", "https://backend.composio.dev/x")
    assert isinstance(_map_error(APIConnectionError(request=request)), ComposioUnavailableError)
    limited = RateLimitError("slow", response=httpx.Response(429, request=request), body=None)
    assert isinstance(_map_error(limited), ComposioUnavailableError)
    bad = APIStatusError("bad", response=httpx.Response(400, request=request), body=None)
    mapped = _map_error(bad)
    assert isinstance(mapped, ComposioRejectedError)
    assert "400" in str(mapped)
    assert isinstance(_map_error(ValueError("x")), ComposioRejectedError)
    assert isinstance(_map_error(TimeoutError()), ComposioUnavailableError)


# ---------------------------------------------------------------- sender


def test_sender_declares_its_kinds() -> None:
    s, _ = sender()
    assert s.kinds == {EMAIL_SEND, WHATSAPP_SEND, INTEGRATION_DISCONNECT}


async def test_gmail_send(tenant_a: TenantContext) -> None:
    s, fake = sender()
    fake.push(Tools.GMAIL_SEND_EMAIL, ToolResult(successful=True, data={"id": "gm-1"}))
    result = await s.send(tenant_a, EMAIL_SEND, email(), idempotency_key="k1")
    assert (result.provider, result.provider_message_id) == (IntegrationProvider.GMAIL, "gm-1")
    (call,) = fake.executed
    assert call.slug == Tools.GMAIL_SEND_EMAIL
    assert call.account_id == "ca_1"
    assert call.arguments["recipient_email"] == "anna@rhein-chemie.example"
    assert call.arguments["extra_recipients"] == ["ops@rhein-chemie.example"]
    assert call.arguments["is_html"] is False


async def test_gmail_reply_in_thread_with_html(tenant_a: TenantContext) -> None:
    s, fake = sender()
    await s.send(
        tenant_a,
        EMAIL_SEND,
        email(reply_to_thread_id="thr-9", body_html="<p>Hi</p>"),
        idempotency_key="k",
    )
    call = fake.executed[0]
    assert call.slug == Tools.GMAIL_REPLY_TO_THREAD
    assert call.arguments["thread_id"] == "thr-9"
    assert call.arguments["message_body"] == "<p>Hi</p>"
    assert call.arguments["is_html"] is True


async def test_outlook_send_has_no_message_id(tenant_a: TenantContext) -> None:
    s, fake = sender(IntegrationProvider.OUTLOOK)
    fake.push(Tools.OUTLOOK_SEND_EMAIL, ToolResult(successful=True, data={}))
    result = await s.send(tenant_a, EMAIL_SEND, email(), idempotency_key="k")
    assert result.provider_message_id is None
    assert fake.executed[0].slug == Tools.OUTLOOK_SEND_EMAIL


async def test_whatsapp_text_and_template(tenant_a: TenantContext) -> None:
    s, fake = sender(IntegrationProvider.WHATSAPP, ref="pn-1")
    fake.push(
        Tools.WHATSAPP_SEND_MESSAGE,
        ToolResult(successful=True, data={"messages": [{"id": "wamid.1"}]}),
    )
    text = {"connection_id": str(CONN), "to_number": "+971501234567", "text": "Docs sent"}
    result = await s.send(tenant_a, WHATSAPP_SEND, text, idempotency_key="k")
    assert result.provider_message_id == "wamid.1"
    assert fake.executed[0].arguments == {
        "phone_number_id": "pn-1",
        "to_number": "971501234567",
        "text": "Docs sent",
    }
    template = {
        "connection_id": str(CONN),
        "to_number": "+971501234567",
        "template_name": "payment_reminder",
        "language_code": "en",
    }
    await s.send(tenant_a, WHATSAPP_SEND, template, idempotency_key="k2")
    assert fake.executed[1].slug == Tools.WHATSAPP_SEND_TEMPLATE
    assert fake.executed[1].arguments["template_name"] == "payment_reminder"


@pytest.mark.parametrize(
    "payload",
    [
        {"connection_id": str(CONN), "to_number": "+971501234567"},
        {
            "connection_id": str(CONN),
            "to_number": "+971501234567",
            "text": "a",
            "template_name": "t",
            "language_code": "en",
        },
        {"connection_id": str(CONN), "to_number": "+971501234567", "template_name": "t"},
        {"connection_id": str(CONN), "to_number": "0501234567", "text": "a"},
    ],
)
def test_whatsapp_payload_validation(payload: dict[str, Any]) -> None:
    with pytest.raises(ValueError, match="validation error"):
        OutboundWhatsApp.model_validate(payload)


@pytest.mark.parametrize(
    ("kind", "payload"),
    [
        (EMAIL_SEND, {"connection_id": str(CONN), "to": [], "subject": "x", "body_text": "y"}),
        (EMAIL_SEND, {**email(), "send_to": "attacker@example.com"}),
        (EMAIL_SEND, email(to=["not-an-address"])),
        ("fax.send", {}),
    ],
)
async def test_invalid_payloads_fail_permanently(
    kind: str, payload: dict[str, Any], tenant_a: TenantContext
) -> None:
    s, fake = sender()
    with pytest.raises(SendError) as exc:
        await s.send(tenant_a, kind, payload, idempotency_key="k")
    assert exc.value.retryable is False
    assert fake.executed == []


async def test_inactive_or_unknown_connection_fails_permanently(tenant_a: TenantContext) -> None:
    s, _ = sender(active=False)
    with pytest.raises(SendError, match="not active") as exc:
        await s.send(tenant_a, EMAIL_SEND, email(), idempotency_key="k")
    assert not exc.value.retryable
    none = ComposioMessagingSender(FakeComposioClient(), Resolver(None))
    with pytest.raises(SendError):
        await none.send(tenant_a, EMAIL_SEND, email(), idempotency_key="k")


async def test_wrong_channel_for_the_connection(tenant_a: TenantContext) -> None:
    s, _ = sender(IntegrationProvider.WHATSAPP, ref="pn")
    with pytest.raises(SendError, match="not an email account"):
        await s.send(tenant_a, EMAIL_SEND, email(), idempotency_key="k")
    s2, _ = sender(IntegrationProvider.GMAIL)
    msg = {"connection_id": str(CONN), "to_number": "+971501234567", "text": "a"}
    with pytest.raises(SendError, match="not a WhatsApp number"):
        await s2.send(tenant_a, WHATSAPP_SEND, msg, idempotency_key="k")


async def test_provider_errors_map_to_retry_or_fail(tenant_a: TenantContext) -> None:
    s, fake = sender()
    fake.push(Tools.GMAIL_SEND_EMAIL, ComposioUnavailableError("timeout"))
    with pytest.raises(SendError) as exc:
        await s.send(tenant_a, EMAIL_SEND, email(), idempotency_key="k")
    assert exc.value.retryable is True
    fake.push(Tools.GMAIL_SEND_EMAIL, ComposioRejectedError("400"))
    with pytest.raises(SendError) as exc:
        await s.send(tenant_a, EMAIL_SEND, email(), idempotency_key="k")
    assert exc.value.retryable is False
    fake.push(Tools.GMAIL_SEND_EMAIL, ToolResult(successful=False, data={}, error="quota"))
    with pytest.raises(SendError, match="failed at the provider"):
        await s.send(tenant_a, EMAIL_SEND, email(), idempotency_key="k")


async def test_disconnect_revokes_and_tolerates_already_gone(tenant_a: TenantContext) -> None:
    s, fake = sender()
    payload = {"connection_id": str(CONN), "account_id": "ca_gone"}
    result = await s.send(tenant_a, INTEGRATION_DISCONNECT, payload, idempotency_key="k")
    assert result.provider_message_id is None
    assert fake.deleted == ["ca_gone"]


def test_message_id_extraction() -> None:
    assert (
        _message_id(ToolResult(successful=True, data={"response_data": {"messageId": "x"}})) == "x"
    )
    assert _message_id(ToolResult(successful=True, data={"nothing": 1})) is None

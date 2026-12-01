"""`MessagingSender` over Composio: email (Gmail, Outlook), WhatsApp, and connection revocation.

Called only by the outbox dispatcher (see `app.clients.channels.base` for the wiring note).
Composio's send tools take no idempotency key, so the dispatcher's at-most-once claim of the
outbox row (status `dispatching`, ADR 0009) is what prevents a double send.
"""

from __future__ import annotations

import contextlib
from collections.abc import Mapping

from pydantic import JsonValue, ValidationError

from app.clients.channels.base import (
    EMAIL_SEND,
    INTEGRATION_DISCONNECT,
    WHATSAPP_SEND,
    ConnectionResolver,
    ConnectionTarget,
    DisconnectRequest,
    OutboundEmail,
    OutboundWhatsApp,
    SendError,
    SendResult,
)
from app.clients.composio.base import (
    ComposioClient,
    ComposioRejectedError,
    ComposioUnavailableError,
    ToolResult,
    Tools,
)
from app.core.integration_constants import IntegrationProvider
from app.core.tenancy import TenantContext

_EMAIL_PROVIDERS = (IntegrationProvider.GMAIL, IntegrationProvider.OUTLOOK)


def _message_id(result: ToolResult) -> str | None:
    """Gmail answers with the sent message's `id`; some tools nest it under `response_data`."""
    for container in (result.data, result.data.get("response_data")):
        if isinstance(container, dict):
            for key in ("id", "message_id", "messageId"):
                value = container.get(key)
                if isinstance(value, str) and value:
                    return value
            messages = container.get("messages")  # WhatsApp Cloud API: {"messages": [{"id"}]}
            if isinstance(messages, list) and messages and isinstance(messages[0], dict):
                wa_id = messages[0].get("id")
                if isinstance(wa_id, str):
                    return wa_id
    return None


class ComposioMessagingSender:
    def __init__(self, composio: ComposioClient, resolve: ConnectionResolver) -> None:
        self._composio = composio
        self._resolve = resolve

    @property
    def kinds(self) -> frozenset[str]:
        return frozenset({EMAIL_SEND, WHATSAPP_SEND, INTEGRATION_DISCONNECT})

    async def send(
        self,
        ctx: TenantContext,
        kind: str,
        payload: Mapping[str, JsonValue],
        *,
        idempotency_key: str,
    ) -> SendResult:
        try:
            match kind:
                case "email.send":
                    return await self._email(ctx, OutboundEmail.model_validate(payload))
                case "whatsapp.send":
                    return await self._whatsapp(ctx, OutboundWhatsApp.model_validate(payload))
                case "integration.disconnect":
                    return await self._disconnect(DisconnectRequest.model_validate(payload))
        except ValidationError as exc:
            raise SendError(f"invalid {kind} payload", retryable=False) from exc
        except ComposioUnavailableError as exc:
            raise SendError(
                f"{kind}: provider unavailable",
                retryable=True,
                delivered_unknown=not exc.not_sent,
            ) from exc
        except ComposioRejectedError as exc:
            raise SendError(f"{kind}: provider rejected the request", retryable=False) from exc
        raise SendError(f"unsupported outbox kind {kind}", retryable=False)

    async def _target(
        self, ctx: TenantContext, payload: OutboundEmail | OutboundWhatsApp
    ) -> ConnectionTarget:
        target = await self._resolve(ctx, payload.connection_id)
        if target is None or not target.active:
            raise SendError("the connection is not active", retryable=False)
        return target

    def _checked(self, result: ToolResult, what: str) -> ToolResult:
        if not result.successful:
            raise SendError(f"{what} failed at the provider", retryable=False)
        return result

    async def _email(self, ctx: TenantContext, email: OutboundEmail) -> SendResult:
        target = await self._target(ctx, email)
        if target.provider not in _EMAIL_PROVIDERS:
            raise SendError("connection is not an email account", retryable=False)
        args: dict[str, JsonValue]
        if target.provider is IntegrationProvider.GMAIL:
            html = email.body_html is not None
            body = email.body_html if email.body_html is not None else email.body_text
            if email.reply_to_thread_id:
                slug = Tools.GMAIL_REPLY_TO_THREAD
                args = {"thread_id": email.reply_to_thread_id, "message_body": body}
            else:
                slug = Tools.GMAIL_SEND_EMAIL
                args = {"subject": email.subject, "body": body}
            args |= {
                "recipient_email": email.to[0],
                "extra_recipients": list(email.to[1:]),
                "cc": list(email.cc),
                "bcc": list(email.bcc),
                "is_html": html,
            }
        else:
            # TODO(verify): OUTLOOK_SEND_EMAIL argument names (the toolkit page lists the tool and
            # its 202 reply, not its parameters); these follow the Gmail tool's naming.
            slug = Tools.OUTLOOK_SEND_EMAIL
            args = {
                "to_email": email.to[0],
                "subject": email.subject,
                "body": email.body_html if email.body_html is not None else email.body_text,
                "is_html": email.body_html is not None,
                "cc_emails": list(email.cc),
                "bcc_emails": list(email.bcc),
            }
        result = self._checked(
            await self._composio.execute(slug, account_id=target.account_id, arguments=args),
            "send email",
        )
        return SendResult(provider=target.provider, provider_message_id=_message_id(result))

    async def _whatsapp(self, ctx: TenantContext, msg: OutboundWhatsApp) -> SendResult:
        target = await self._target(ctx, msg)
        if target.provider is not IntegrationProvider.WHATSAPP or not target.provider_account_ref:
            raise SendError("connection is not a WhatsApp number", retryable=False)
        args: dict[str, JsonValue] = {
            "phone_number_id": target.provider_account_ref,
            "to_number": msg.to_number.lstrip("+"),
        }
        if msg.template_name is not None:
            slug = Tools.WHATSAPP_SEND_TEMPLATE
            args |= {"template_name": msg.template_name, "language_code": msg.language_code}
        else:
            slug = Tools.WHATSAPP_SEND_MESSAGE
            args["text"] = msg.text
        result = self._checked(
            await self._composio.execute(slug, account_id=target.account_id, arguments=args),
            "send WhatsApp message",
        )
        return SendResult(provider=target.provider, provider_message_id=_message_id(result))

    async def _disconnect(self, req: DisconnectRequest) -> SendResult:
        # Already gone at Composio (rejected): revocation achieved, nothing to retry.
        with contextlib.suppress(ComposioRejectedError):
            await self._composio.delete_account(req.account_id)
        return SendResult(provider=None, provider_message_id=None)

"""Carries out `notification.email` outbox items with the system mailer (ADR 0076).

Plugs into the outbox dispatcher as an action sender (`app.clients.channels.base.MessagingSender`).
The recipient is the member's own address, written into the payload when the notification was
produced from our membership data; nothing here picks recipients.
"""

from __future__ import annotations

from collections.abc import Mapping

from pydantic import JsonValue, ValidationError

from app.clients.channels.base import SendError, SendResult
from app.clients.mailer.base import MailerError, SystemEmail, SystemMailer
from app.core.record_constants import NOTIFICATION_EMAIL_KIND, SUPPORT_EMAIL_KIND
from app.core.tenancy import TenantContext


class NotificationEmailSender:
    def __init__(self, mailer: SystemMailer) -> None:
        self._mailer = mailer

    @property
    def kinds(self) -> frozenset[str]:
        return frozenset({NOTIFICATION_EMAIL_KIND})

    async def send(
        self,
        ctx: TenantContext,
        kind: str,
        payload: Mapping[str, JsonValue],
        *,
        idempotency_key: str,
    ) -> SendResult:
        try:
            email = SystemEmail.model_validate(
                {k: payload.get(k) for k in ("to", "subject", "body_text")}
            )
        except ValidationError as exc:
            raise SendError("malformed notification email", retryable=False) from exc
        try:
            message_id = await self._mailer.send(email, idempotency_key=idempotency_key)
        except MailerError as exc:
            raise SendError(str(exc), retryable=exc.retryable) from exc
        return SendResult(provider=None, provider_message_id=message_id)


# --- #55 support requests
class SupportEmailSender:
    """Carries out `support.email`: a customer's request to the EximFlow support inbox.

    The only recipient is the configured inbox. The payload supplies the subject and body; a `to`
    in it, or anything from the request, is never used.
    """

    def __init__(self, mailer: SystemMailer, inbox: str) -> None:
        self._mailer = mailer
        self._inbox = inbox

    @property
    def kinds(self) -> frozenset[str]:
        return frozenset({SUPPORT_EMAIL_KIND})

    async def send(
        self,
        ctx: TenantContext,
        kind: str,
        payload: Mapping[str, JsonValue],
        *,
        idempotency_key: str,
    ) -> SendResult:
        try:
            email = SystemEmail.model_validate(
                {
                    "to": self._inbox,
                    "subject": payload.get("subject"),
                    "body_text": payload.get("body_text"),
                    # The requesting member's own address (from membership data), so the support
                    # team's reply reaches them.
                    "reply_to": payload.get("reply_to") or None,
                }
            )
        except ValidationError as exc:
            raise SendError("malformed support email", retryable=False) from exc
        try:
            message_id = await self._mailer.send(email, idempotency_key=idempotency_key)
        except MailerError as exc:
            raise SendError(str(exc), retryable=exc.retryable) from exc
        return SendResult(provider=None, provider_message_id=message_id)

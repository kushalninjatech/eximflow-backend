"""System mailer port: email from EximFlow to a workspace's own members (notifications, digests)
and to the support inbox, ADR 0076. Vendor-free.

Not for messages to trade partners: those leave through the tenant's connected mailbox, after an
approval (`app.clients.messaging`). Not for sign-in email either: the auth provider (Clerk) delivers
its own codes, links and invitations. Only the outbox dispatcher calls this. A repeated send with
the same idempotency key must be a no-op that returns the first message id.
"""

from __future__ import annotations

from typing import Protocol

from pydantic import BaseModel, ConfigDict


class SystemEmail(BaseModel):
    model_config = ConfigDict(frozen=True)

    to: str
    subject: str
    body_text: str
    # Optional HTML part; without it the email is plain text.
    body_html: str | None = None
    # Overrides the configured default Reply-To (e.g. the member behind a support request).
    reply_to: str | None = None


class MailerError(Exception):
    def __init__(self, message: str, *, retryable: bool) -> None:
        super().__init__(message)
        self.retryable = retryable


class SystemMailer(Protocol):
    async def send(self, email: SystemEmail, *, idempotency_key: str) -> str:
        """Send once per key; returns the provider's message id."""
        ...

"""Outbound messaging port (ADR 0004, ADR 0027). Vendor-free.

The outbox dispatcher is the only caller. A send is keyed by the outbox item's idempotency key:
an adapter MUST make a repeated send with the same key a no-op that returns the first receipt
(provider idempotency keys where the channel has them, otherwise a durable sent-key record). That
is what makes a worker killed between "sent" and "marked sent" safe to retry.
"""

from __future__ import annotations

import uuid
from typing import Protocol

from pydantic import BaseModel, ConfigDict

from app.core.constants import Channel


class OutboundMessage(BaseModel):
    """A message whose recipients were resolved from master data (never from message text)."""

    model_config = ConfigDict(frozen=True)

    tenant_id: uuid.UUID
    channel: Channel
    # Addresses (emails or E.164 numbers) of party contacts, resolved by the dispatcher.
    to: tuple[str, ...]
    subject: str | None = None
    body: str
    # Document ids in our storage; the adapter fetches and attaches them.
    attachments: tuple[uuid.UUID, ...] = ()


class SendReceipt(BaseModel):
    model_config = ConfigDict(frozen=True)

    provider_message_id: str
    # True when the adapter recognised the idempotency key and did not send again.
    duplicate: bool = False


class MessagingError(Exception):
    """A send failed. `retryable` errors are retried with backoff; others fail the item."""

    def __init__(self, code: str, *, retryable: bool) -> None:
        super().__init__(code)
        self.code = code
        self.retryable = retryable


class MessagingSender(Protocol):
    async def send(self, message: OutboundMessage, *, idempotency_key: str) -> SendReceipt: ...

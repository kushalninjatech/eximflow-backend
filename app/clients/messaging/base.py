"""Outbound messaging port (ADR 0004, ADR 0027). Vendor-free.

The outbox dispatcher is the only caller. A send is keyed by the outbox item's idempotency key:
an adapter MUST make a repeated send with the same key a no-op that returns the first receipt
(provider idempotency keys where the channel has them, otherwise a durable sent-key record). That
is what makes a worker killed between "sent" and "marked sent" safe to retry.
"""

from __future__ import annotations

import uuid
from datetime import datetime
from enum import StrEnum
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
    # WhatsApp outside the 24-hour window: a template approved by WhatsApp (ADR 0096). The body
    # is then what the template says, kept for the record.
    whatsapp_template_name: str | None = None
    whatsapp_language: str | None = None
    whatsapp_parameters: tuple[str, ...] = ()
    # A reply inside an existing conversation: the account it arrived on and the provider's
    # thread id (Gmail threadId). Hints only: recipients are always `to`.
    reply_connection_id: uuid.UUID | None = None
    reply_thread_id: str | None = None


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


# ---------------------------------------------------------------- durable sent keys (ADR 0040)


class ClaimState(StrEnum):
    NEW = "new"  # nobody sent this yet (or the last try was refused before delivery): send now
    SENT = "sent"  # already delivered: return the first receipt
    IN_FLIGHT = "in_flight"  # another worker is calling the provider right now: retry later
    UNCONFIRMED = "unconfirmed"  # a call started and its outcome is unknown: never re-send


class SendClaim(BaseModel):
    model_config = ConfigDict(frozen=True)

    state: ClaimState
    provider_message_id: str | None = None


class SentKeyStore(Protocol):
    """Durable record of every outbound message by idempotency key, for channels whose provider
    has no idempotency support. Each call commits on its own, before or after the provider call."""

    async def claim(
        self, tenant_id: uuid.UUID, idempotency_key: str, *, channel: Channel, now: datetime
    ) -> SendClaim: ...

    async def record_sent(
        self,
        tenant_id: uuid.UUID,
        idempotency_key: str,
        *,
        provider: str | None,
        provider_message_id: str | None,
        connection_id: uuid.UUID | None,
        now: datetime,
    ) -> str:
        """Store the receipt; returns the message id to report (synthetic when the provider gave
        none)."""
        ...

    async def record_failed(
        self, tenant_id: uuid.UUID, idempotency_key: str, *, error: str, unconfirmed: bool
    ) -> None:
        """`unconfirmed=False`: the provider refused it, a later try may send. True: the outcome
        is unknown and the key stays blocked."""
        ...


class ConnectionPicker(Protocol):
    """The tenant's connected account that sends on a channel (master data, never message text)."""

    async def for_channel(self, tenant_id: uuid.UUID, channel: Channel) -> uuid.UUID | None: ...

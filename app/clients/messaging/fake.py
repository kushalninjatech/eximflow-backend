"""Fake messaging sender: records sends and dedupes by idempotency key, the way real adapters must
(provider idempotency). Tests script failures and crashes through `fail_next` / `crash_after_send`.
"""

from __future__ import annotations

from collections import Counter
from dataclasses import dataclass, field

from app.clients.messaging.base import MessagingError, OutboundMessage, SendReceipt
from app.core.ids import new_id


class SimulatedCrashError(BaseException):
    """Stands in for a worker being killed: not an Exception, so nothing catches it by accident."""


@dataclass
class FakeMessagingSender:
    # Messages that actually "left the company", one per idempotency key.
    delivered: dict[str, OutboundMessage] = field(default_factory=dict)
    receipts: dict[str, SendReceipt] = field(default_factory=dict)
    # Every call, including deduplicated repeats.
    calls: Counter[str] = field(default_factory=Counter)
    # Scripted failures, consumed one per call: MessagingError instances.
    fail_next: list[MessagingError] = field(default_factory=list)
    # Simulate the worker dying right after the provider accepted the message.
    crash_after_send: bool = False

    async def send(self, message: OutboundMessage, *, idempotency_key: str) -> SendReceipt:
        self.calls[idempotency_key] += 1
        if idempotency_key in self.receipts:
            first = self.receipts[idempotency_key]
            return SendReceipt(provider_message_id=first.provider_message_id, duplicate=True)
        if self.fail_next:
            raise self.fail_next.pop(0)
        receipt = SendReceipt(provider_message_id=f"fake-{new_id().hex[:16]}")
        self.delivered[idempotency_key] = message
        self.receipts[idempotency_key] = receipt
        if self.crash_after_send:
            self.crash_after_send = False
            raise SimulatedCrashError("worker killed after send")
        return receipt


__all__ = ["FakeMessagingSender", "MessagingError", "SimulatedCrashError"]

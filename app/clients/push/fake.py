"""Fake web push client (development/test): records what would have been sent."""

from __future__ import annotations

from dataclasses import dataclass, field

from app.clients.push.base import PushError, PushMessage, PushTarget


@dataclass
class FakeWebPushClient:
    sent: list[tuple[PushTarget, PushMessage]] = field(default_factory=list)
    # Errors to raise on the next sends, one per call, in order.
    fail_next: list[PushError] = field(default_factory=list)

    async def send(self, target: PushTarget, message: PushMessage, *, ttl_s: int) -> None:
        if self.fail_next:
            raise self.fail_next.pop(0)
        self.sent.append((target, message))

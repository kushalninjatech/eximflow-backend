"""Fake system mailer (development/test): records each email once per idempotency key."""

from __future__ import annotations

from dataclasses import dataclass, field

from app.clients.mailer.base import MailerError, SystemEmail
from app.core.ids import new_id


@dataclass
class FakeSystemMailer:
    sent: dict[str, SystemEmail] = field(default_factory=dict)
    ids: dict[str, str] = field(default_factory=dict)
    fail_next: list[MailerError] = field(default_factory=list)

    async def send(self, email: SystemEmail, *, idempotency_key: str) -> str:
        if idempotency_key in self.ids:
            return self.ids[idempotency_key]
        if self.fail_next:
            raise self.fail_next.pop(0)
        message_id = f"fake-mail-{new_id().hex[:16]}"
        self.sent[idempotency_key] = email
        self.ids[idempotency_key] = message_id
        return message_id

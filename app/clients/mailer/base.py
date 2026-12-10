"""System mailer port: email from EximFlow to a workspace's own members (notifications, digests),
ADR 0076. Vendor-free.

Not for messages to trade partners: those leave through the tenant's connected mailbox, after an
approval (`app.clients.messaging`). Only the outbox dispatcher calls this. A repeated send with the
same idempotency key must be a no-op that returns the first message id.

An email may carry stored files as attachments (#890, ADR 0076 amendment 2): at most
`MAX_ATTACHMENTS` files and `MAX_ATTACHMENT_BYTES` of raw data in all.
"""

from __future__ import annotations

import re
from typing import Final, Protocol, Self

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

MAX_ATTACHMENTS: Final = 5
MAX_ATTACHMENT_BYTES: Final = 10 * 1024 * 1024  # total raw bytes per email
_MIME_TYPE: Final = r"^[\w.+-]+/[\w.+-]+$"
# Path separators, C0/C1 controls, and bidi controls that could disguise an extension
# (e.g. "report\u202exlsx.exe" shows as "reportexe.xlsx").
_BAD_NAME_CHARS: Final = re.compile(
    r"[/\\\x00-\x1f\x7f-\x9f\u200e\u200f\u202a-\u202e\u2066-\u2069]"
)


class SystemAttachment(BaseModel):
    model_config = ConfigDict(frozen=True)

    file_name: str = Field(min_length=1, max_length=200)
    mime_type: str = Field(min_length=1, max_length=100, pattern=_MIME_TYPE)
    data: bytes

    @field_validator("file_name")
    @classmethod
    def _plain_name(cls, value: str) -> str:
        if _BAD_NAME_CHARS.search(value):
            raise ValueError("file name has a path separator or a control character")
        return value


class SystemEmail(BaseModel):
    model_config = ConfigDict(frozen=True)

    to: str
    subject: str
    body_text: str
    attachments: tuple[SystemAttachment, ...] = ()

    @model_validator(mode="after")
    def _attachment_limits(self) -> Self:
        if len(self.attachments) > MAX_ATTACHMENTS:
            raise ValueError(f"at most {MAX_ATTACHMENTS} attachments")
        if sum(len(a.data) for a in self.attachments) > MAX_ATTACHMENT_BYTES:
            raise ValueError("attachments are too large")
        return self


class MailerError(Exception):
    def __init__(self, message: str, *, retryable: bool) -> None:
        super().__init__(message)
        self.retryable = retryable


class SystemMailer(Protocol):
    async def send(self, email: SystemEmail, *, idempotency_key: str) -> str:
        """Send once per key; returns the provider's message id."""
        ...

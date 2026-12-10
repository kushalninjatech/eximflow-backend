"""Carries out `notification.email` outbox items with the system mailer (ADR 0076).

Plugs into the outbox dispatcher as an action sender (`app.clients.channels.base.MessagingSender`).
The recipient is the member's own address, written into the payload when the notification was
produced from our membership data; nothing here picks recipients.

A `notification.email` payload may list stored files to attach (#890, ADR 0076 amendment 2):
`attachments: [{storage_key, file_name, mime_type}]`, tenant-relative keys under
`ATTACHMENT_KEY_PREFIXES` only. They are loaded from storage under the item's tenant when it is
sent; without them storage is never touched.
"""

from __future__ import annotations

from collections.abc import Callable, Mapping
from typing import Final

from pydantic import BaseModel, ConfigDict, JsonValue, TypeAdapter, ValidationError

from app.clients.channels.base import SendError, SendResult
from app.clients.mailer.base import (
    MAX_ATTACHMENT_BYTES,
    MAX_ATTACHMENTS,
    MailerError,
    SystemAttachment,
    SystemEmail,
    SystemMailer,
)
from app.clients.storage.base import ObjectStorage
from app.core.exceptions import NotFoundError
from app.core.platform_ops_constants import OPERATOR_EMAIL_KIND, PLATFORM_TENANT_ID
from app.core.record_constants import NOTIFICATION_EMAIL_KIND, SUPPORT_EMAIL_KIND
from app.core.tenancy import TenantContext

# Storage keys a member email may attach (report schedule runs, #281).
ATTACHMENT_KEY_PREFIXES: Final = ("report-schedules/",)
_MALFORMED: Final = "malformed notification email"


class _AttachmentRef(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)

    storage_key: str
    file_name: str
    mime_type: str


_ATTACHMENT_REFS: Final = TypeAdapter(list[_AttachmentRef])


def _allowed_key(key: str) -> bool:
    """Under an allowed prefix, and no `..` segment that could climb out of it."""
    return key.startswith(ATTACHMENT_KEY_PREFIXES) and ".." not in key.split("/")


class NotificationEmailSender:
    def __init__(
        self, mailer: SystemMailer, storage: Callable[[], ObjectStorage] | None = None
    ) -> None:
        self._mailer = mailer
        self._storage = storage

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
        attachments = await self._attachments(ctx, payload.get("attachments"))
        try:
            email = SystemEmail.model_validate(
                {
                    **{k: payload.get(k) for k in ("to", "subject", "body_text")},
                    "attachments": attachments,
                }
            )
        except ValidationError as exc:
            raise SendError(_MALFORMED, retryable=False) from exc
        try:
            message_id = await self._mailer.send(email, idempotency_key=idempotency_key)
        except MailerError as exc:
            raise SendError(str(exc), retryable=exc.retryable) from exc
        return SendResult(provider=None, provider_message_id=message_id)

    async def _attachments(
        self, ctx: TenantContext, raw: JsonValue | None
    ) -> tuple[SystemAttachment, ...]:
        """The payload's files loaded from storage, in order; () when it lists none."""
        if raw is None or raw == []:
            return ()
        try:
            refs = _ATTACHMENT_REFS.validate_python(raw)
        except ValidationError as exc:
            raise SendError(_MALFORMED, retryable=False) from exc
        if (
            len(refs) > MAX_ATTACHMENTS
            or self._storage is None
            or not all(_allowed_key(r.storage_key) for r in refs)
        ):
            raise SendError(_MALFORMED, retryable=False)
        storage = self._storage()
        # Sizes first: nothing is downloaded when the files are missing or too large together.
        total = 0
        for ref in refs:
            size = await storage.size(ctx, ref.storage_key)
            if size is None:
                raise SendError("attachment_missing", retryable=False)
            total += size
            if total > MAX_ATTACHMENT_BYTES:
                raise SendError("attachments_too_large", retryable=False)
        loaded: list[tuple[_AttachmentRef, bytes]] = []
        total = 0
        for ref in refs:
            try:
                data = await storage.get(ctx, ref.storage_key)
            except NotFoundError as exc:
                raise SendError("attachment_missing", retryable=False) from exc
            total += len(data)
            if total > MAX_ATTACHMENT_BYTES:  # replaced by a larger file since its size was read
                raise SendError("attachments_too_large", retryable=False)
            loaded.append((ref, data))
        try:
            return tuple(
                SystemAttachment(file_name=ref.file_name, mime_type=ref.mime_type, data=data)
                for ref, data in loaded
            )
        except ValidationError as exc:
            raise SendError(_MALFORMED, retryable=False) from exc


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
                }
            )
        except ValidationError as exc:
            raise SendError("malformed support email", retryable=False) from exc
        try:
            message_id = await self._mailer.send(email, idempotency_key=idempotency_key)
        except MailerError as exc:
            raise SendError(str(exc), retryable=exc.retryable) from exc
        return SendResult(provider=None, provider_message_id=message_id)


# --- #713 sign-up approval
class OperatorEmailSender:
    """Carries out `operator.email`: a plain-text email from EximFlow to a person who is not a
    member of the workspace whose outbox holds it (the decline notice of a sign-up rides the
    platform workspace's outbox, ADR 0705). Only our own code enqueues it, with the address read
    from our users table when an operator decided; nothing a customer typed names the recipient.
    """

    def __init__(self, mailer: SystemMailer) -> None:
        self._mailer = mailer

    @property
    def kinds(self) -> frozenset[str]:
        return frozenset({OPERATOR_EMAIL_KIND})

    async def send(
        self,
        ctx: TenantContext,
        kind: str,
        payload: Mapping[str, JsonValue],
        *,
        idempotency_key: str,
    ) -> SendResult:
        if ctx.tenant_id != PLATFORM_TENANT_ID:
            # Only the platform workspace's outbox may carry it (ADR 0705).
            raise SendError("operator email outside the platform workspace", retryable=False)
        try:
            email = SystemEmail.model_validate(
                {k: payload.get(k) for k in ("to", "subject", "body_text")}
            )
        except ValidationError as exc:
            raise SendError("malformed operator email", retryable=False) from exc
        try:
            message_id = await self._mailer.send(email, idempotency_key=idempotency_key)
        except MailerError as exc:
            raise SendError(str(exc), retryable=exc.retryable) from exc
        return SendResult(provider=None, provider_message_id=message_id)


# --- end #713

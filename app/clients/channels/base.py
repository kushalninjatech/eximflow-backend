"""Outbound channel adapters the outbox dispatcher calls (hard rule 4; ADR 0035).

WIRING NOTE FOR THE OUTBOX DISPATCHER (`app/clients/messaging/`, built in parallel):

Nothing in this package is called from request handlers or workflows. The dispatcher claims an
`outbox` row and, by its `kind`, hands the row's payload to the adapter registered for that kind:

    sender = ComposioMessagingSender(get_composio(), resolver)    # app/clients/channels/composio.py
    for kind in sender.kinds:                                      # "email.send", "whatsapp.send",
        registry[kind] = sender                                    # "integration.disconnect"
    ...
    result = await registry[item.kind].send(ctx, item.kind, item.payload,
                                            idempotency_key=item.idempotency_key)
    item.provider_message_id = result.provider_message_id

`resolver` maps a connection id to its Composio account; build it with
`app.services.integration_service.connection_resolver(sessions)`. Attachments are document ids;
the sender reads them through an `AttachmentLoader`
(`app.services.delivery_service.DocumentAttachments(sessions, storage)`, ADR 0108). Errors: `SendError.retryable`
True means back off and retry, False means mark the item failed (don't retry).

Payloads are validated with the models below, so a malformed outbox row fails permanently instead
of sending something half-formed. Recipients in a payload were resolved from master data and
approved before the row was written (hard rules 2 and 3); adapters never pick recipients.
"""

from __future__ import annotations

import uuid
from collections.abc import Mapping
from dataclasses import dataclass
from typing import Annotated, Protocol

from pydantic import BaseModel, ConfigDict, Field, JsonValue, StringConstraints, model_validator

from app.core.integration_constants import IntegrationProvider
from app.core.message_constants import MAX_ATTACHMENTS, WHATSAPP_CAPTION_MAX
from app.core.tenancy import TenantContext

EMAIL_SEND = "email.send"
WHATSAPP_SEND = "whatsapp.send"
INTEGRATION_DISCONNECT = "integration.disconnect"

E164 = Annotated[str, StringConstraints(pattern=r"^\+[1-9]\d{6,14}$")]
# No separators or brackets: Outlook's `to` is one comma-separated string (ADR 0108), so an
# address containing ',' or ';' could add a recipient nobody approved.
EmailAddress = Annotated[
    str, StringConstraints(pattern=r"^[^@\s,;<>\"]+@[^@\s,;<>\"]+\.[A-Za-z]{2,}$")
]


class _Payload(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)


class OutboundEmail(_Payload):
    connection_id: uuid.UUID
    to: Annotated[list[EmailAddress], Field(min_length=1, max_length=50)]
    cc: Annotated[list[EmailAddress], Field(max_length=50)] = Field(default_factory=list)
    bcc: Annotated[list[EmailAddress], Field(max_length=50)] = Field(default_factory=list)
    subject: Annotated[str, Field(max_length=500)]
    body_text: Annotated[str, Field(max_length=200_000)]
    body_html: Annotated[str, Field(max_length=500_000)] | None = None
    # Reply inside an existing provider thread (Gmail threadId).
    reply_to_thread_id: str | None = None
    # Our documents (ids); the adapter loads, stages and attaches them (ADR 0108).
    attachments: Annotated[list[uuid.UUID], Field(max_length=MAX_ATTACHMENTS)] = Field(
        default_factory=list
    )


class OutboundWhatsApp(_Payload):
    connection_id: uuid.UUID
    to_number: E164
    text: Annotated[str, Field(min_length=1, max_length=4096)] | None = None
    # Outside WhatsApp's 24-hour window only approved templates may be sent (BUILD_PROMPT §13),
    # with their body variables in order (positional `{{1}}`, `{{2}}`...).
    template_name: Annotated[str, Field(max_length=512)] | None = None
    language_code: Annotated[str, Field(max_length=16)] | None = None
    template_parameters: Annotated[
        list[Annotated[str, Field(min_length=1, max_length=1024)]], Field(max_length=20)
    ] = Field(default_factory=list)
    # One document, inside the window only; `text` is then its caption (ADR 0108).
    document_id: uuid.UUID | None = None

    @model_validator(mode="after")
    def _one_body(self) -> OutboundWhatsApp:
        if self.template_name is not None:
            if self.text is not None or self.document_id is not None:
                raise ValueError("a template is sent on its own")
            if self.language_code is None:
                raise ValueError("a template needs its language_code")
        elif self.text is None and self.document_id is None:
            raise ValueError("send text, a document or a template")
        elif self.template_parameters:
            raise ValueError("parameters belong to a template")
        if self.document_id is not None and len(self.text or "") > WHATSAPP_CAPTION_MAX:
            raise ValueError("a caption is at most 1024 characters")
        return self


class DisconnectRequest(_Payload):
    connection_id: uuid.UUID
    account_id: str


class SendResult(BaseModel):
    model_config = ConfigDict(frozen=True)

    provider: IntegrationProvider | None
    # None when the provider doesn't return one (Outlook's send answers 202 without an id).
    provider_message_id: str | None


class SendError(Exception):
    """`retryable`: trying again later may work. `delivered_unknown`: the provider may have
    delivered it anyway (a timeout or dropped connection after the request left), so a retry
    could send it twice (ADR 0040). `code`: a specific outbox error code (`copy.OUTBOX_ERRORS`)
    when the generic "rejected" / "unavailable" would hide what a person can fix."""

    def __init__(
        self,
        message: str,
        *,
        retryable: bool,
        delivered_unknown: bool = False,
        code: str | None = None,
    ) -> None:
        super().__init__(message)
        self.retryable = retryable
        self.delivered_unknown = delivered_unknown
        self.code = code


@dataclass(frozen=True, slots=True)
class ConnectionTarget:
    provider: IntegrationProvider
    account_id: str
    active: bool
    provider_account_ref: str | None = None  # WhatsApp phone_number_id


@dataclass(frozen=True, slots=True)
class AttachmentFile:
    """One of our stored documents, read for sending: its bytes match the stored hash."""

    document_id: uuid.UUID
    filename: str
    mime_type: str
    content: bytes


class AttachmentLoader(Protocol):
    """Reads a document the approved message attaches, inside the tenant (RLS). None when it is
    gone (archived, deleted, or its bytes no longer match)."""

    async def __call__(
        self, ctx: TenantContext, document_id: uuid.UUID
    ) -> AttachmentFile | None: ...


class ConnectionResolver(Protocol):
    async def __call__(
        self, ctx: TenantContext, connection_id: uuid.UUID
    ) -> ConnectionTarget | None: ...


class MessagingSender(Protocol):
    """What the outbox dispatcher calls for each item whose kind is in `kinds`."""

    @property
    def kinds(self) -> frozenset[str]: ...

    async def send(
        self,
        ctx: TenantContext,
        kind: str,
        payload: Mapping[str, JsonValue],
        *,
        idempotency_key: str,
    ) -> SendResult: ...

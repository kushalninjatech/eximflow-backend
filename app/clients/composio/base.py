"""Composio port (ADR 0004, 0035): connected accounts, triggers and tool execution.

Composio holds the OAuth credentials for Gmail, Outlook and WhatsApp Business; we store only its
connected-account id (BUILD_PROMPT §12). Verified against composio 0.34.0 and
https://docs.composio.dev on 2026-12-01:

- `connected_accounts.link(user_id, auth_config_id, callback_url=)` returns a ConnectionRequest
  (`id`, `status`, `redirect_url`); `initiate` is deprecated for Composio-managed OAuth.
- `connected_accounts.get(nanoid)` status is one of INITIALIZING, INITIATED, ACTIVE, FAILED,
  EXPIRED, INACTIVE, REVOKED; `connected_accounts.delete(nanoid)`.
- `triggers.create(slug, connected_account_id=, trigger_config=)` returns `trigger_id`.
- `tools.execute(slug, arguments, connected_account_id=, user_id=)` returns
  `{"data", "error", "successful"}`.

Our Composio `user_id` is the tenant id, so one tenant's connections never mix with another's.
"""

from __future__ import annotations

from typing import Protocol

from pydantic import BaseModel, ConfigDict, JsonValue

from app.core.integration_constants import IntegrationProvider

# Toolkit slugs used for auth configs and connected accounts.
TOOLKITS: dict[IntegrationProvider, str] = {
    IntegrationProvider.GMAIL: "gmail",
    IntegrationProvider.OUTLOOK: "outlook",
    IntegrationProvider.WHATSAPP: "whatsapp",
}

# New-message triggers. TODO(verify): Composio's WhatsApp toolkit documents only
# WHATSAPP_MESSAGE_STATUS_UPDATED_TRIGGER; inbound WhatsApp messages need a trigger (or Meta webhook
# forwarding) that we could not verify, so no trigger is created for WhatsApp yet.
NEW_MESSAGE_TRIGGERS: dict[IntegrationProvider, str | None] = {
    IntegrationProvider.GMAIL: "GMAIL_NEW_GMAIL_MESSAGE",
    IntegrationProvider.OUTLOOK: "OUTLOOK_MESSAGE_TRIGGER",
    IntegrationProvider.WHATSAPP: None,
}


class Tools:
    """Tool slugs we call (verified on the toolkit pages, 2026-12-01)."""

    GMAIL_SEND_EMAIL = "GMAIL_SEND_EMAIL"  # recipient_email, subject, body, is_html, cc, bcc
    GMAIL_REPLY_TO_THREAD = "GMAIL_REPLY_TO_THREAD"  # thread_id, recipient_email, message_body
    GMAIL_FETCH_MESSAGE = "GMAIL_FETCH_MESSAGE_BY_MESSAGE_ID"  # message_id, format
    GMAIL_GET_ATTACHMENT = "GMAIL_GET_ATTACHMENT"  # message_id, attachment_id, file_name
    OUTLOOK_SEND_EMAIL = "OUTLOOK_SEND_EMAIL"  # returns 202 without a message id
    OUTLOOK_GET_MESSAGE = "OUTLOOK_GET_MESSAGE"  # message_id
    WHATSAPP_SEND_MESSAGE = "WHATSAPP_SEND_MESSAGE"  # phone_number_id, to_number, text
    WHATSAPP_SEND_TEMPLATE = "WHATSAPP_SEND_TEMPLATE_MESSAGE"  # + template_name, language_code
    WHATSAPP_DOWNLOAD_MEDIA = "WHATSAPP_DOWNLOAD_MEDIA"


class ComposioError(Exception):
    """Base error. Messages are safe to log; they never carry tokens or message bodies."""


class ComposioUnavailableError(ComposioError):
    """Transient: network, timeout, rate limit, 5xx. Retry later.

    `not_sent` is True only when the request certainly did nothing (rate limited before it was
    processed). A timeout or a dropped connection may have reached the provider (ADR 0040).
    """

    def __init__(self, message: str = "", *, not_sent: bool = False) -> None:
        super().__init__(message)
        self.not_sent = not_sent


class ComposioRejectedError(ComposioError):
    """Permanent: bad request, unknown account, revoked access. Retrying won't help."""


class ConnectionLink(BaseModel):
    model_config = ConfigDict(frozen=True)

    account_id: str
    redirect_url: str | None
    status: str


class AccountState(BaseModel):
    model_config = ConfigDict(frozen=True)

    account_id: str
    status: str
    toolkit: str | None = None

    @property
    def active(self) -> bool:
        return self.status == "ACTIVE"

    @property
    def broken(self) -> bool:
        return self.status in {"FAILED", "EXPIRED", "INACTIVE", "REVOKED"}


class ToolResult(BaseModel):
    model_config = ConfigDict(frozen=True)

    successful: bool
    data: dict[str, JsonValue]
    error: str | None = None


class ComposioClient(Protocol):
    async def create_connect_link(
        self, *, user_id: str, auth_config_id: str, callback_url: str | None
    ) -> ConnectionLink: ...

    async def get_account(self, account_id: str) -> AccountState: ...

    async def delete_account(self, account_id: str) -> None: ...

    async def create_trigger(
        self, *, slug: str, account_id: str, config: dict[str, JsonValue]
    ) -> str: ...

    async def execute(
        self, slug: str, *, account_id: str, arguments: dict[str, JsonValue]
    ) -> ToolResult: ...

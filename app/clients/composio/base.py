"""Composio port (ADR 0004, 0035): connected accounts, triggers and tool execution.

Composio holds the OAuth credentials for Gmail, Outlook and WhatsApp Business; we store only its
connected-account id (BUILD_PROMPT §12). Verified against composio 0.34.0 and
https://docs.composio.dev on 2026-12-01:

- `connected_accounts.link(user_id, auth_config_id, callback_url=)` returns a ConnectionRequest
  (`id`, `status`, `redirect_url`); `initiate` is deprecated for Composio-managed OAuth.
- `connected_accounts.get(nanoid)` status is one of INITIALIZING, INITIATED, ACTIVE, FAILED,
  EXPIRED, INACTIVE, REVOKED; `connected_accounts.delete(nanoid)`.
- `triggers.create(slug, connected_account_id=, trigger_config=)` returns `trigger_id`.
- `tools.execute(slug, arguments, connected_account_id=, version=)` returns
  `{"data", "error", "successful"}`. Without a pinned toolkit version the SDK resolves "latest" and
  raises `ToolVersionRequiredError` (composio/core/models/tools.py), so every execute carries the
  version pinned in `COMPOSIO_TOOLKIT_VERSIONS` (ADR 0108).
- Files (ADR 0108): a tool's file input is an object `{name, mimetype, s3key}` (SDK
  `FileUploadable`). We stage it ourselves in two steps, `client.files.create_presigned_url(
  toolkit_slug, tool_slug, filename, mimetype, md5)` then an HTTP PUT of the bytes; the SDK's
  automatic upload/download stays off. A tool's file output is `{name, mimetype, s3url}` (SDK
  `FileDownloadable`), downloaded with a size cap.

Our Composio `user_id` is the tenant id, so one tenant's connections never mix with another's.
"""

from __future__ import annotations

from collections.abc import Mapping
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
    """Tool slugs we call and their arguments (toolkit pages on docs.composio.dev, gmail and
    outlook 20261120_00, whatsapp 20261116_00, read 2026-12-01)."""

    # recipient_email, extra_recipients[], cc[], bcc[], subject, body, is_html, attachment
    GMAIL_SEND_EMAIL = "GMAIL_SEND_EMAIL"
    # thread_id, recipient_email, extra_recipients[], cc[], bcc[], message_body, is_html, attachment
    GMAIL_REPLY_TO_THREAD = "GMAIL_REPLY_TO_THREAD"
    GMAIL_FETCH_MESSAGE = "GMAIL_FETCH_MESSAGE_BY_MESSAGE_ID"  # message_id, format
    # message_id, attachment_id, file_name -> a downloadable file {name, mimetype, s3url}
    GMAIL_GET_ATTACHMENT = "GMAIL_GET_ATTACHMENT"
    # to (comma-separated), subject, body, is_html, cc_emails[], bcc_emails[], attachment,
    # save_to_sent_items; Microsoft Graph answers 202 without a message id
    OUTLOOK_SEND_EMAIL = "OUTLOOK_SEND_EMAIL"
    OUTLOOK_GET_MESSAGE = "OUTLOOK_GET_MESSAGE"  # message_id (attachments are not included)
    # message_id, response_detail -> data.response_data.value [{id, name, size, contentType}]
    OUTLOOK_LIST_ATTACHMENTS = "OUTLOOK_LIST_OUTLOOK_ATTACHMENTS"
    # message_id, attachment_id, file_name -> a downloadable file {name, mimetype, s3url}
    OUTLOOK_DOWNLOAD_ATTACHMENT = "OUTLOOK_DOWNLOAD_OUTLOOK_ATTACHMENT"
    WHATSAPP_SEND_MESSAGE = "WHATSAPP_SEND_MESSAGE"  # phone_number_id, to_number, text
    # phone_number_id, to_number, template_name, language_code, components[]
    WHATSAPP_SEND_TEMPLATE = "WHATSAPP_SEND_TEMPLATE_MESSAGE"
    # phone_number_id, media_type, file_to_upload {name, mimetype, s3key} -> media id
    WHATSAPP_UPLOAD_MEDIA = "WHATSAPP_UPLOAD_MEDIA"
    # phone_number_id, to_number, media_id, media_type, filename, caption
    WHATSAPP_SEND_MEDIA_BY_ID = "WHATSAPP_SEND_MEDIA_BY_ID"
    # media_id -> url (valid 5 minutes), mime_type, sha256, file_size
    WHATSAPP_GET_MEDIA_INFO = "WHATSAPP_GET_MEDIA_INFO"
    # media_url (from GET_MEDIA_INFO) -> a downloadable file {name, mimetype, s3url}
    WHATSAPP_DOWNLOAD_MEDIA = "WHATSAPP_DOWNLOAD_MEDIA"


def toolkit_of(slug: str) -> str | None:
    """The toolkit a tool slug belongs to (`GMAIL_SEND_EMAIL` -> `gmail`), if it is one of ours."""
    prefix = slug.split("_", 1)[0].lower()
    return prefix if prefix in TOOLKITS.values() or prefix in DRIVE_TOOLKITS else None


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


class StagedFile(BaseModel):
    """A file uploaded to Composio's storage for one tool, passed as that tool's file argument."""

    model_config = ConfigDict(frozen=True)

    name: str
    mimetype: str
    s3key: str

    def as_argument(self) -> dict[str, JsonValue]:
        # TODO(verify): exact item schema of the tools' `attachment` / `file_to_upload` inputs
        # (`scripts/composio_smoke.py` prints it); this is the SDK's `FileUploadable` shape.
        return {"name": self.name, "mimetype": self.mimetype, "s3key": self.s3key}


class RemoteFile(BaseModel):
    """A file a tool returned (`{name, mimetype, s3url}`). Its bytes are untrusted content."""

    model_config = ConfigDict(frozen=True)

    s3url: str
    name: str | None = None
    mimetype: str | None = None


def find_remote_file(data: Mapping[str, JsonValue], *, depth: int = 3) -> RemoteFile | None:
    """The first `{.., s3url}` object in a tool result (`data`, `data.file`, `data.response_data`,
    ...). TODO(verify): where GMAIL_GET_ATTACHMENT / WHATSAPP_DOWNLOAD_MEDIA put it."""
    url = data.get("s3url")
    if isinstance(url, str) and url.startswith("https://"):
        name, mimetype = data.get("name"), data.get("mimetype")
        return RemoteFile(
            s3url=url,
            name=name if isinstance(name, str) else None,
            mimetype=mimetype if isinstance(mimetype, str) else None,
        )
    if depth <= 0:
        return None
    for value in data.values():
        if isinstance(value, dict):
            found = find_remote_file(value, depth=depth - 1)
            if found is not None:
                return found
    return None


def file_mimetype(value: str | None) -> str:
    """Composio refuses a mimetype without a '/' (`pdf`); fall back to a generic binary type."""
    cleaned = (value or "").split(";", 1)[0].strip().lower()
    return cleaned if "/" in cleaned.strip("/") else "application/octet-stream"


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
    ) -> ToolResult:
        """Runs `slug` at the toolkit version pinned in settings, never "latest" (ADR 0108)."""
        ...

    async def stage_file(
        self, *, tool_slug: str, filename: str, mimetype: str, content: bytes
    ) -> StagedFile:
        """Upload `content` for `tool_slug` (its toolkit is taken from the slug). Nothing reaches
        anyone: transient failures are `ComposioUnavailableError(not_sent=True)`."""
        ...

    async def download_file(self, file: RemoteFile, *, max_bytes: int) -> bytes:
        """Fetch a file a tool returned, with timeouts and at most `max_bytes` (larger, a blocked
        address or a 4xx is `ComposioRejectedError`; network trouble is unavailable)."""
        ...


# --- #332 drives: toolkits the drive port runs through this client (ADR 0418). Their versions
# are pinned by the drive factory (`app.clients.drives.factory`); without a pin a call is refused.
DRIVE_TOOLKITS: frozenset[str] = frozenset({"googledrive"})

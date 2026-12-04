"""Resend system mailer (`MAILER_PROVIDER=resend`).

Verified on 2026-12-05 against https://resend.com/docs/api-reference/emails/send-email,
https://resend.com/docs/dashboard/emails/idempotency-keys, https://resend.com/docs/api-reference/errors
and https://resend.com/docs/api-reference/introduction:

- `POST {base}/emails`, `Authorization: Bearer <key>`. A `User-Agent` header is required (403
  without it).
- Body: `from` ("Name <address>" allowed), `to`, `subject`, `html`, `text`, `reply_to`.
  Without `text` Resend derives it from `html`.
- Success: 200 `{"id": "<message id>"}`.
- `Idempotency-Key` (1-256 chars) is remembered for 24 hours: a repeat with the same body returns the
  first response without sending again; a repeat with a different body is 409
  `invalid_idempotent_request`; a repeat while the first is in flight is 409
  `concurrent_idempotent_requests` (retry later).
- 429 (rate limit or quota), 409 `concurrent_idempotent_requests`/`resource_locked`, 500 and 503 are
  worth retrying; 400/401/403/404/422 are not (key, domain or payload problems).

TODO(verify): the error body format is not documented as a schema; we read `name`/`message` when
present and otherwise keep the raw text.
"""

from __future__ import annotations

import httpx

from app.clients.mailer.base import MailerError, SystemEmail
from app.core.config import Settings

RETRYABLE_STATUS = frozenset({409, 429, 500, 502, 503, 504})
USER_AGENT = "eximflow-backend/1.0"


class ResendSystemMailer:
    def __init__(
        self,
        client: httpx.AsyncClient,
        *,
        from_name: str,
        from_address: str,
        reply_to: str | None,
    ) -> None:
        self._client = client
        self._from = _display_address(from_name, from_address)
        self._reply_to = reply_to

    @classmethod
    def from_settings(cls, settings: Settings) -> ResendSystemMailer:
        key = settings.resend_api_key
        if key is None:
            from app.core.exceptions import ConfigError

            raise ConfigError("MAILER_PROVIDER=resend needs RESEND_API_KEY")
        client = httpx.AsyncClient(
            base_url=settings.resend_api_url.rstrip("/") + "/",
            headers={
                "Authorization": f"Bearer {key.get_secret_value()}",
                "User-Agent": USER_AGENT,
            },
            timeout=15,
        )
        return cls(
            client,
            from_name=settings.mailer_from_name,
            from_address=settings.mailer_from_address,
            reply_to=settings.mailer_reply_to.strip() or None,
        )

    @property
    def sender(self) -> str:
        return self._from

    async def send(self, email: SystemEmail, *, idempotency_key: str) -> str:
        body: dict[str, object] = {
            "from": self._from,
            "to": [email.to],
            "subject": email.subject,
        }
        if email.body_text:
            body["text"] = email.body_text
        if email.body_html:
            body["html"] = email.body_html
        if "text" not in body and "html" not in body:
            body["text"] = " "
        reply_to = email.reply_to or self._reply_to
        if reply_to:
            body["reply_to"] = reply_to
        try:
            resp = await self._client.post(
                "emails", json=body, headers={"Idempotency-Key": idempotency_key[:256]}
            )
        except httpx.HTTPError as exc:
            raise MailerError(f"resend unreachable: {type(exc).__name__}", retryable=True) from exc
        if resp.status_code >= 300:
            raise MailerError(
                f"resend {resp.status_code}: {_error_detail(resp)}",
                retryable=resp.status_code in RETRYABLE_STATUS,
            )
        message_id = _message_id(resp)
        if not message_id:
            raise MailerError("resend answered without a message id", retryable=True)
        return message_id


def _display_address(name: str, address: str) -> str:
    """`EximFlow <notifications@eximflow.online>`; quotes keep a name with a comma intact."""
    name = name.replace('"', "").strip()
    if not name:
        return address
    if any(c in name for c in ",;:<>()[]@"):
        name = f'"{name}"'
    return f"{name} <{address}>"


def _message_id(resp: httpx.Response) -> str | None:
    try:
        data = resp.json()
    except ValueError:
        return None
    value = data.get("id") if isinstance(data, dict) else None
    return str(value) if value else None


def _error_detail(resp: httpx.Response) -> str:
    try:
        data = resp.json()
    except ValueError:
        return resp.text[:300]
    if isinstance(data, dict):
        parts = [str(data[k]) for k in ("name", "message") if data.get(k)]
        if parts:
            return ": ".join(parts)[:300]
    return resp.text[:300]

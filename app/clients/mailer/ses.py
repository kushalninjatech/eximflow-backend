"""Amazon SES v2 system mailer (`MAILER_PROVIDER=ses`), ADR 0076 / 0069.

Calls SES v2 `SendEmail` with `Simple` content (text body). Credentials come from boto3's default
chain (the ECS task role in a cell), never static keys. boto3 is synchronous, so each call runs in
`asyncio.to_thread`.

SES has no idempotency key, so the port's "same key returns the first message id" is kept in Redis:
`mailer:sent:<key>` -> message id, 7-day TTL; checked before sending, written after success. The check-then-send is not atomic: two concurrent
sends with one key could both reach SES; the outbox lease keeps one dispatcher per row, which is
what prevents it. A failed Redis write after SES accepted the message is logged and ignored, so a
retry never double-sends because of the cache.

Error mapping, checked 2026-12-06 against the botocore 1.44.15 `sesv2` service model for
`SendEmail` and the SES v2 API reference
(https://docs.aws.amazon.com/ses/latest/APIReference-V2/API_SendEmail.html):
- retryable: `TooManyRequestsException`, generic throttling codes, `LimitExceededException`
  (sending quota, clears with time), HTTP 5xx, connection/read timeouts;
- not retryable: `MessageRejected`, `MailFromDomainNotVerifiedException`,
  `AccountSuspendedException`, `SendingPausedException`, `BadRequestException`,
  `NotFoundException`, and any other 4xx.

Attachments (#890, ADR 0076 amendment 2) ride in `Content.Simple.Attachments` (`RawContent` raw
bytes, which the SDK base64-encodes; `FileName`; `ContentType`; `ContentDisposition=ATTACHMENT`;
`ContentTransferEncoding=BASE64`), added only when the email has some. Checked 2026-12-11 against
the botocore 1.44.15 `sesv2` service model (`Message.Attachments`, `Attachment` with `RawContent`
and `FileName` required) and the SES v2 API reference
(https://docs.aws.amazon.com/ses/latest/APIReference-V2/API_Attachment.html).

Logs carry the message id, a hash of the recipient and the attachment count only, never the body,
the address or a file's name or bytes.
"""

from __future__ import annotations

import asyncio
import hashlib
from typing import TYPE_CHECKING, Any, Final

import boto3
import structlog
from botocore.config import Config
from botocore.exceptions import BotoCoreError, ClientError
from redis.exceptions import RedisError

from app.clients.mailer.base import MailerError, SystemEmail
from app.core.config import Settings
from app.core.exceptions import ConfigError

if TYPE_CHECKING:
    from mypy_boto3_sesv2.client import SESV2Client
    from redis.asyncio import Redis

log = structlog.get_logger(__name__)

SENT_KEY_PREFIX: Final = "mailer:sent:"
SENT_TTL_SECONDS: Final = 7 * 24 * 3600
_RETRYABLE_CODES: Final = frozenset(
    {
        "TooManyRequestsException",
        "LimitExceededException",
        "Throttling",
        "ThrottlingException",
        "RequestLimitExceeded",
        "ServiceUnavailable",
        "InternalFailure",
        "RequestTimeout",
    }
)


def _recipient_hash(address: str) -> str:
    return hashlib.sha256(address.strip().lower().encode()).hexdigest()[:12]


class SesSystemMailer:
    def __init__(
        self, settings: Settings, *, redis: Redis, client: SESV2Client | None = None
    ) -> None:
        region = settings.mailer_ses_region
        if client is None and not region:
            raise ConfigError("MAILER_SES_REGION is required when MAILER_PROVIDER=ses")
        self._from = settings.mailer_from_address
        self._config_set = settings.mailer_ses_configuration_set
        self._redis = redis
        self._client: SESV2Client = client or boto3.client(
            "sesv2",
            region_name=region,
            config=Config(connect_timeout=2, read_timeout=10, retries={"max_attempts": 1}),
        )

    async def send(self, email: SystemEmail, *, idempotency_key: str) -> str:
        key = SENT_KEY_PREFIX + idempotency_key
        try:
            seen = await self._redis.get(key)
        except RedisError as exc:
            log.warning("ses_dedupe_read_failed", error=type(exc).__name__)
            raise MailerError(
                f"SES dedupe store unavailable: {type(exc).__name__}", retryable=True
            ) from None
        if seen:
            return seen.decode() if isinstance(seen, bytes) else str(seen)
        params: dict[str, Any] = {
            "FromEmailAddress": self._from,
            "Destination": {"ToAddresses": [email.to]},
            "Content": {
                "Simple": {
                    "Subject": {"Data": email.subject, "Charset": "UTF-8"},
                    "Body": {"Text": {"Data": email.body_text, "Charset": "UTF-8"}},
                }
            },
        }
        if email.attachments:
            params["Content"]["Simple"]["Attachments"] = [
                {
                    "RawContent": a.data,
                    "FileName": a.file_name,
                    "ContentType": a.mime_type,
                    "ContentDisposition": "ATTACHMENT",
                    "ContentTransferEncoding": "BASE64",
                }
                for a in email.attachments
            ]
        if self._config_set:
            params["ConfigurationSetName"] = self._config_set
        try:
            resp = await asyncio.to_thread(self._client.send_email, **params)
        except ClientError as exc:
            raise self._map(exc, email) from None
        except BotoCoreError as exc:  # connect/read timeouts, endpoint errors
            log.warning(
                "ses_send_failed", recipient=_recipient_hash(email.to), error=type(exc).__name__
            )
            raise MailerError(
                f"SES transport error: {type(exc).__name__}", retryable=True
            ) from None
        message_id = str(resp["MessageId"])
        try:
            await self._redis.set(key, message_id, ex=SENT_TTL_SECONDS)
        except RedisError as exc:  # SES already accepted it: never fail (a retry would resend)
            log.warning("ses_dedupe_write_failed", message_id=message_id, error=type(exc).__name__)
        log.info(
            "ses_sent",
            message_id=message_id,
            recipient=_recipient_hash(email.to),
            attachments=len(email.attachments),
        )
        return message_id

    @staticmethod
    def _map(exc: ClientError, email: SystemEmail) -> MailerError:
        err = exc.response.get("Error", {})
        code = str(err.get("Code", "Unknown"))
        status = int(exc.response.get("ResponseMetadata", {}).get("HTTPStatusCode", 0))
        retryable = code in _RETRYABLE_CODES or status >= 500
        log.warning(
            "ses_send_failed",
            recipient=_recipient_hash(email.to),
            code=code,
            status=status,
            retryable=retryable,
        )
        return MailerError(f"SES {code}", retryable=retryable)

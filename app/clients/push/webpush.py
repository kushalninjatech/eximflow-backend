"""Web Push with VAPID (RFC 8030 + 8292) and `aes128gcm` payload encryption (RFC 8291), through
`pywebpush` 2.5.0 (ADR 0432).

`pywebpush.webpush` is synchronous (it uses `requests`), so every send runs in a worker thread.
Mapping of the push service's answer: 2xx accepted; 404 and 410 the subscription is gone;
429, 5xx, timeouts and connection errors are retryable; any other 4xx (a bad request, rejected
VAPID credentials, too large) is not.
"""

from __future__ import annotations

import asyncio
import json

from pydantic import SecretStr
from pywebpush import WebPushException, webpush

from app.clients.push.base import PushError, PushMessage, PushTarget

GONE = frozenset({404, 410})


class PyWebPushClient:
    def __init__(self, *, private_key: SecretStr, subject: str, timeout_s: float = 10.0) -> None:
        self._private_key = private_key
        self._subject = subject
        self._timeout_s = timeout_s

    async def send(self, target: PushTarget, message: PushMessage, *, ttl_s: int) -> None:
        try:
            await asyncio.to_thread(self._send_sync, target, message, ttl_s)
        except WebPushException as exc:
            status = exc.response.status_code if exc.response is not None else None
            if status is None:
                raise PushError("push service unreachable", retryable=True) from exc
            raise PushError(
                f"push service answered {status}",
                retryable=status == 429 or status >= 500,
                gone=status in GONE,
                status_code=status,
            ) from exc
        except OSError as exc:  # requests' connection and timeout errors are OSErrors
            raise PushError("push service unreachable", retryable=True) from exc

    def _send_sync(self, target: PushTarget, message: PushMessage, ttl_s: int) -> None:
        response = webpush(
            subscription_info={
                "endpoint": target.endpoint,
                "keys": {"p256dh": target.p256dh, "auth": target.auth},
            },
            data=json.dumps(message.model_dump(), separators=(",", ":")),
            vapid_private_key=self._private_key.get_secret_value(),
            vapid_claims={"sub": self._subject},
            content_encoding="aes128gcm",
            ttl=ttl_s,
            timeout=self._timeout_s,
        )
        status = getattr(response, "status_code", 201)
        if status >= 300:
            # pywebpush raises for 4xx/5xx itself; a 3xx (not followed) is a failure too.
            raise PushError(f"push service answered {status}", retryable=False, status_code=status)

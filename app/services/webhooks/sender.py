"""Carries `webhook.deliver` outbox items to the customer's endpoint (ADR 0147, hard rule 4).

The outbox dispatcher (ADR 0027) owns retries: it claims the item, calls `send`, and on a
`SendError` retries with exponential backoff and jitter (up to its attempt limit) or fails the
item. This sender, like every adapter, holds no transaction across the network call:

1. read the delivery and its subscription (archived or disabled: fail for good, no request);
2. POST the stored payload's exact bytes, signed (Standard Webhooks) with the current secret and,
   during a rotation overlap, the previous one;
3. record the attempt, update the subscription's health and, after `disable_after` failures in a
   row spanning at least `min_failing`, turn the subscription off (`webhook_subscription.disabled`
   notifies the people who manage integrations) and cancel its queued deliveries.

A 2xx answer is success; anything else (3xx included: redirects aren't followed), a timeout or a
connection error is retried. An address on a private network is never retried.
"""

from __future__ import annotations

import uuid
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import datetime, timedelta

from pydantic import JsonValue

from app.clients.channels.base import SendError, SendResult
from app.clients.webhooks.base import WebhookResponse, WebhookTransport, WebhookTransportError
from app.core import clock, copy
from app.core.constants import AuditAction
from app.core.logging import get_logger
from app.core.platform_constants import (
    WEBHOOK_DELIVER_KIND,
    WebhookDisabledReason,
    WebhookStatus,
)
from app.core.tenancy import TenantContext
from app.core.webhook_delivery import body_bytes, delivery_headers
from app.db.session import SessionMaker, tenant_session
from app.models.platform_access import WebhookDeliveryAttempt, WebhookSubscription
from app.repositories.activity import AuditRepository, EventRepository
from app.repositories.platform_access import (
    WebhookDeliveryRepository,
    WebhookSubscriptionRepository,
)
from app.services.webhooks.support import SUBJECT

log = get_logger("webhooks")


@dataclass(frozen=True)
class SenderSettings:
    timeout_s: float = 10.0
    disable_after: int = 20
    min_failing: timedelta = timedelta(hours=24)


@dataclass(frozen=True)
class _Prepared:
    subscription_id: uuid.UUID
    url: str
    body: bytes
    headers: dict[str, str]
    attempt_no: int


@dataclass(frozen=True)
class _Outcome:
    ok: bool
    status_code: int | None
    duration_ms: int | None
    error: str | None
    excerpt: str | None
    blocked: bool = False


class WebhookDeliverySender:
    """An outbox action sender (`app.clients.channels.base.MessagingSender` protocol)."""

    def __init__(
        self,
        sessions: SessionMaker,
        transport: WebhookTransport,
        settings: SenderSettings | None = None,
    ) -> None:
        self._sessions = sessions
        self._transport = transport
        self._settings = settings or SenderSettings()

    @property
    def kinds(self) -> frozenset[str]:
        return frozenset({WEBHOOK_DELIVER_KIND})

    async def send(
        self,
        ctx: TenantContext,
        kind: str,
        payload: Mapping[str, JsonValue],
        *,
        idempotency_key: str,
    ) -> SendResult:
        try:
            delivery_id = uuid.UUID(str(payload["delivery_id"]))
        except (KeyError, ValueError) as exc:
            raise SendError("malformed webhook item", retryable=False, code="webhook_gone") from exc
        prepared = await self._prepare(ctx, delivery_id)
        outcome = await self._post(prepared)
        disabled = await self._record(ctx, delivery_id, prepared, outcome)
        if outcome.ok:
            return SendResult(provider=None, provider_message_id=f"http-{outcome.status_code}")
        if outcome.blocked:
            raise SendError(
                outcome.error or "blocked", retryable=False, code="webhook_blocked_target"
            )
        if disabled:
            raise SendError("subscription disabled", retryable=False, code="webhook_disabled")
        raise SendError(outcome.error or "failed", retryable=True, code="webhook_failed")

    # ------------------------------------------------------------ steps

    async def _prepare(self, ctx: TenantContext, delivery_id: uuid.UUID) -> _Prepared:
        async with tenant_session(ctx, self._sessions) as s:
            delivery = await WebhookDeliveryRepository(s).get(delivery_id)
            sub = (
                await WebhookSubscriptionRepository(s).get(delivery.subscription_id)
                if delivery is not None
                else None
            )
            if delivery is None or sub is None or sub.archived_at is not None:
                raise SendError("subscription gone", retryable=False, code="webhook_gone")
            if sub.status != WebhookStatus.ACTIVE.value:
                raise SendError("subscription disabled", retryable=False, code="webhook_disabled")
            now = clock.now()
            body = body_bytes(delivery.payload)
            return _Prepared(
                subscription_id=sub.id,
                url=sub.url,
                body=body,
                headers=delivery_headers(
                    secrets_=_signing_secrets(sub, now),
                    message_id=str(delivery.event_id),
                    sent_at=now,
                    body=body,
                ),
                attempt_no=delivery.attempts + 1,
            )

    async def _post(self, prepared: _Prepared) -> _Outcome:
        try:
            response: WebhookResponse = await self._transport.post(
                prepared.url,
                body=prepared.body,
                headers=prepared.headers,
                timeout_s=self._settings.timeout_s,
            )
        except WebhookTransportError as exc:
            return _Outcome(
                ok=False,
                status_code=None,
                duration_ms=exc.duration_ms,
                error=str(exc)[:300],
                excerpt=None,
                blocked=exc.blocked,
            )
        except Exception as exc:
            log.exception("webhook_transport_error")
            return _Outcome(False, None, None, type(exc).__name__, None)
        return _Outcome(
            ok=response.ok,
            status_code=response.status_code,
            duration_ms=response.duration_ms,
            error=None if response.ok else f"HTTP {response.status_code}",
            excerpt=response.excerpt,
        )

    async def _record(
        self,
        ctx: TenantContext,
        delivery_id: uuid.UUID,
        prepared: _Prepared,
        outcome: _Outcome,
    ) -> bool:
        """Log the attempt and the subscription's health. True when this failure turned the
        subscription off."""
        now = clock.now()
        async with tenant_session(ctx, self._sessions) as s:
            deliveries = WebhookDeliveryRepository(s)
            delivery = await deliveries.get_locked(delivery_id)
            sub = await WebhookSubscriptionRepository(s).get_locked(prepared.subscription_id)
            if delivery is None or sub is None:
                return False
            await deliveries.add_attempt(
                WebhookDeliveryAttempt(
                    tenant_id=ctx.tenant_id,
                    delivery_id=delivery.id,
                    attempt_no=prepared.attempt_no,
                    created_at=now,
                    succeeded=outcome.ok,
                    status_code=outcome.status_code,
                    duration_ms=outcome.duration_ms,
                    error=outcome.error,
                    response_excerpt=(outcome.excerpt or None) and outcome.excerpt[:500],
                )
            )
            delivery.attempts = prepared.attempt_no
            delivery.last_attempt_at = now
            delivery.last_status_code = outcome.status_code
            delivery.last_error = outcome.error
            if outcome.ok:
                delivery.delivered_at = now
                sub.consecutive_failures = 0
                sub.failing_since = None
                sub.last_success_at = now
                await deliveries.flush()
                return False
            sub.consecutive_failures += 1
            sub.failing_since = sub.failing_since or now
            sub.last_failure_at = now
            if not self._should_disable(sub, now):
                await deliveries.flush()
                return False
            await self._disable(ctx, sub, deliveries, now)
            return True

    def _should_disable(self, sub: WebhookSubscription, now: datetime) -> bool:
        return (
            sub.status == WebhookStatus.ACTIVE.value
            and sub.consecutive_failures >= self._settings.disable_after
            and sub.failing_since is not None
            and now - sub.failing_since >= self._settings.min_failing
        )

    async def _disable(
        self,
        ctx: TenantContext,
        sub: WebhookSubscription,
        deliveries: WebhookDeliveryRepository,
        now: datetime,
    ) -> None:
        sub.status = WebhookStatus.DISABLED.value
        sub.disabled_reason = WebhookDisabledReason.FAILING.value
        sub.disabled_at = now
        sub.version += 1
        await deliveries.flush()
        cancelled = await deliveries.cancel_pending(sub.id, reason="webhook_disabled")
        line = copy.PLATFORM_ACCESS["hook_auto_disabled"].format(
            url=sub.url, failures=sub.consecutive_failures
        )
        db = deliveries.db
        await AuditRepository(db).record(
            ctx,
            action=AuditAction.UPDATE,
            subject_type=SUBJECT,
            subject_id=sub.id,
            summary=line[:500],
            changes={"status": {"from": "active", "to": "disabled"}},
        )
        await EventRepository(db).append(
            ctx,
            type="webhook_subscription.disabled",
            subject_type=SUBJECT,
            subject_id=sub.id,
            payload={
                "url": sub.url,
                "failures": sub.consecutive_failures,
                "reason": WebhookDisabledReason.FAILING.value,
                "cancelled_deliveries": cancelled,
            },
        )
        log.warning(
            "webhook_subscription_disabled",
            subscription_id=str(sub.id),
            failures=sub.consecutive_failures,
        )


def _signing_secrets(sub: WebhookSubscription, now: datetime) -> list[str]:
    secrets_ = [sub.secret]
    if (
        sub.previous_secret
        and sub.previous_secret_expires_at is not None
        and sub.previous_secret_expires_at > now
    ):
        secrets_.append(sub.previous_secret)
    return secrets_

"""Carries `notification.push` outbox items to a member's browser (ADR 0432, hard rule 4).

An outbox action sender (`app.clients.channels.base.MessagingSender`). Like every adapter it holds
no transaction across the network call:

1. read the subscription and check, inside the tenant's RLS transaction, that it is still on, that
   the notification is still the device owner's and that they are still an active member who may
   read the record (`notification_delivery.push_recipient_problem`); any "no" fails the item for
   good, nothing is sent;
2. send `{title, body, url}` through the push client;
3. record the result on the subscription: success clears the failure count; 404/410 turns the
   subscription off; any other failure counts, and the fifth in a row turns it off.
"""

from __future__ import annotations

import uuid
from collections.abc import Mapping

from pydantic import JsonValue, ValidationError

from app.clients.channels.base import SendError, SendResult
from app.clients.push.base import PushError, PushMessage, PushTarget, WebPushClient
from app.core import clock, copy
from app.core.constants import AuditAction
from app.core.logging import get_logger
from app.core.record_constants import NOTIFICATION_PUSH_KIND, PUSH_DISABLE_AFTER_FAILURES
from app.core.tenancy import TenantContext
from app.db.session import SessionMaker, tenant_session
from app.repositories.activity import AuditRepository, EventRepository
from app.repositories.notification import NotificationRepository
from app.repositories.push_subscription import PushSubscriptionRepository
from app.repositories.records import MemberDirectory
from app.services.notification_delivery import push_recipient_problem
from app.services.push_service import SUBJECT

log = get_logger("push")

# How long a push service keeps a message for a device that is offline (seconds).
PUSH_TTL_S = 24 * 60 * 60


class PushDeliverySender:
    def __init__(
        self, sessions: SessionMaker, client: WebPushClient, *, ttl_s: int = PUSH_TTL_S
    ) -> None:
        self._sessions = sessions
        self._client = client
        self._ttl_s = ttl_s

    @property
    def kinds(self) -> frozenset[str]:
        return frozenset({NOTIFICATION_PUSH_KIND})

    async def send(
        self,
        ctx: TenantContext,
        kind: str,
        payload: Mapping[str, JsonValue],
        *,
        idempotency_key: str,
    ) -> SendResult:
        try:
            subscription_id = uuid.UUID(str(payload["subscription_id"]))
            notification_id = uuid.UUID(str(payload["notification_id"]))
            message = PushMessage.model_validate(
                {k: payload.get(k) for k in ("title", "body", "url")}
            )
        except (KeyError, ValueError, ValidationError) as exc:
            raise SendError("malformed push item", retryable=False) from exc
        if not message.url.startswith("/") or message.url.startswith("//"):
            raise SendError("push url is not an in-app path", retryable=False)
        target = await self._prepare(ctx, subscription_id, notification_id)
        try:
            await self._client.send(target, message, ttl_s=self._ttl_s)
        except PushError as exc:
            disabled = await self._record_failure(ctx, subscription_id, exc)
            raise SendError(
                str(exc), retryable=exc.retryable and not disabled and not exc.gone
            ) from exc
        except Exception as exc:
            log.exception("push_client_error")
            await self._record_failure(
                ctx, subscription_id, PushError(type(exc).__name__, retryable=True)
            )
            raise SendError(type(exc).__name__, retryable=True) from exc
        await self._record_success(ctx, subscription_id)
        return SendResult(provider=None, provider_message_id=f"push-{idempotency_key[-16:]}")

    async def _prepare(
        self, ctx: TenantContext, subscription_id: uuid.UUID, notification_id: uuid.UUID
    ) -> PushTarget:
        async with tenant_session(ctx, self._sessions) as s:
            sub = await PushSubscriptionRepository(s).get(subscription_id)
            if sub is None or sub.disabled_at is not None:
                raise SendError("subscription is off", retryable=False)
            problem = await push_recipient_problem(
                NotificationRepository(s),
                MemberDirectory(s),
                user_id=sub.user_id,
                notification_id=notification_id,
            )
            if problem is not None:
                raise SendError(problem, retryable=False)
            return PushTarget(endpoint=sub.endpoint, p256dh=sub.p256dh, auth=sub.auth)

    async def _record_success(self, ctx: TenantContext, subscription_id: uuid.UUID) -> None:
        async with tenant_session(ctx, self._sessions) as s:
            repo = PushSubscriptionRepository(s)
            sub = await repo.get_locked(subscription_id)
            if sub is None:
                return
            sub.last_success_at = clock.now()
            sub.failure_count = 0
            await repo.flush()

    async def _record_failure(
        self, ctx: TenantContext, subscription_id: uuid.UUID, error: PushError
    ) -> bool:
        """Count the failure; True when it turned the subscription off."""
        async with tenant_session(ctx, self._sessions) as s:
            repo = PushSubscriptionRepository(s)
            sub = await repo.get_locked(subscription_id)
            if sub is None or sub.disabled_at is not None:
                return sub is not None
            sub.failure_count += 1
            off = error.gone or sub.failure_count >= PUSH_DISABLE_AFTER_FAILURES
            if off:
                sub.disabled_at = clock.now()
                await AuditRepository(s).record(
                    ctx,
                    action=AuditAction.UPDATE,
                    subject_type=SUBJECT,
                    subject_id=sub.id,
                    summary=copy.PUSH_SUBSCRIPTION["disabled"],
                    changes={"disabled_at": {"from": None, "to": sub.disabled_at.isoformat()}},
                )
                await EventRepository(s).append(
                    ctx,
                    type="push_subscription.disabled",
                    subject_type=SUBJECT,
                    subject_id=sub.id,
                    payload={"audience_user_ids": [str(sub.user_id)]},
                )
            await repo.flush()
            return off

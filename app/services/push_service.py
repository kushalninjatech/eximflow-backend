"""Web push: a member's own device subscriptions and the queueing of pushes (ADR 0432).

- `GET /me/push-config`: whether push is on and the public VAPID key the browser subscribes with.
- `POST/DELETE /me/push-subscriptions`: a member registers or removes their own devices.
- `enqueue_pushes`: for a new notification, one `notification.push` outbox item per active
  subscription of its recipient (hard rule 4: delivery only through the outbox).

The text of a push never comes from the notification: it is one fixed line per kind
(`copy.NOTIFICATION_PUSH_TEXT`), because lock screens are public.
"""

from __future__ import annotations

import hmac
import uuid
from collections.abc import Sequence
from datetime import datetime

from app.core import clock, copy
from app.core.config import Settings, get_settings
from app.core.constants import AuditAction
from app.core.exceptions import ConflictError
from app.core.record_constants import (
    NOTIFICATION_PUSH_KIND,
    NOTIFICATION_PUSH_SUBJECT,
    NotificationKind,
)
from app.core.tenancy import TenantContext
from app.models.push_subscription import PushSubscription
from app.repositories.activity import AuditRepository, EventRepository
from app.repositories.push_subscription import PushSubscriptionRepository
from app.repositories.reliability import OutboxRepository
from app.schemas.push import (
    PushConfigRead,
    PushSubscriptionCreate,
    PushSubscriptionDelete,
    PushSubscriptionRead,
)

SUBJECT = "push_subscription"
EVENT_TYPES = {
    AuditAction.CREATE: "push_subscription.created",
    AuditAction.UPDATE: "push_subscription.moved",
    AuditAction.DELETE: "push_subscription.removed",
}


def push_text(kind: NotificationKind | str) -> tuple[str, str]:
    """(title, body) of the push for a kind of notification."""
    text = copy.NOTIFICATION_PUSH_TEXT[kind.value if isinstance(kind, NotificationKind) else kind]
    return text["title"], text["body"]


def push_payload(
    *,
    kind: NotificationKind,
    subscription_id: uuid.UUID,
    notification_id: uuid.UUID,
) -> dict[str, str]:
    """The outbox payload: what the browser shows (`title`, `body`, `url`) and which of our rows
    it is for. No keys and no endpoint: the sender reads those from the subscription itself."""
    title, body = push_text(kind)
    return {
        "title": title,
        "body": body,
        "url": copy.NOTIFICATION_PUSH_URL,
        "subscription_id": str(subscription_id),
        "notification_id": str(notification_id),
        "summary": body,
    }


async def enqueue_pushes(
    outbox: OutboxRepository,
    *,
    tenant_id: uuid.UUID,
    kind: NotificationKind,
    notification_id: uuid.UUID,
    subscriptions: Sequence[PushSubscription],
    now: datetime,
) -> int:
    """One outbox item per active subscription; returns how many were queued."""
    for sub in subscriptions:
        await outbox.enqueue(
            tenant_id=tenant_id,
            kind=NOTIFICATION_PUSH_KIND,
            payload=push_payload(
                kind=kind, subscription_id=sub.id, notification_id=notification_id
            ),
            idempotency_key=f"notification-push:{notification_id}:{sub.id}",
            now=now,
            subject_type=NOTIFICATION_PUSH_SUBJECT,
            subject_id=notification_id,
        )
    return len(subscriptions)


def _same_keys(row: PushSubscription, data: PushSubscriptionCreate) -> bool:
    return hmac.compare_digest(row.p256dh.encode(), data.keys.p256dh.encode()) and (
        hmac.compare_digest(row.auth.encode(), data.keys.auth.encode())
    )


class PushService:
    def __init__(
        self,
        ctx: TenantContext,
        user_id: uuid.UUID,
        subscriptions: PushSubscriptionRepository,
        audit: AuditRepository,
        events: EventRepository,
        settings: Settings | None = None,
    ) -> None:
        self._ctx = ctx
        self._user = user_id
        self._subs = subscriptions
        self._audit = audit
        self._events = events
        self._settings = settings or get_settings()

    def config(self) -> PushConfigRead:
        if not self._settings.web_push_enabled:
            return PushConfigRead(enabled=False, public_key=None)
        return PushConfigRead(enabled=True, public_key=self._settings.web_push_vapid_public_key)

    async def subscribe(self, data: PushSubscriptionCreate) -> tuple[PushSubscriptionRead, bool]:
        """Register this device for the caller. `(read, created)`: the same endpoint again keeps
        its id (and turns a disabled one back on); a device another member of this workspace had
        registered moves to the caller, because the browser is now theirs (only when the keys match
        or the old registration is off; a live device with other keys is refused, 409)."""
        row = await self._subs.by_endpoint(data.endpoint, lock=True)
        if row is None:
            row = await self._subs.add_once(
                PushSubscription(
                    tenant_id=self._ctx.tenant_id,
                    user_id=self._user,
                    endpoint=data.endpoint,
                    p256dh=data.keys.p256dh,
                    auth=data.keys.auth,
                    user_agent=data.user_agent,
                )
            )
            if row is not None:
                await self._written(row, AuditAction.CREATE, copy.PUSH_SUBSCRIPTION["created"])
                return PushSubscriptionRead(id=row.id), True
            # Two requests for the same new endpoint raced; the other one won.
            row = await self._subs.by_endpoint(data.endpoint, lock=True)
            if row is None:  # pragma: no cover - the winner's row is committed or ours failed
                raise RuntimeError("push subscription vanished")
        taken_over = row.user_id != self._user
        previous_user = row.user_id
        if taken_over and row.disabled_at is None and not _same_keys(row, data):
            # Another member's live device with different keys is not this browser: refuse, so
            # knowing an endpoint cannot break someone else's push.
            raise ConflictError(
                copy.PUSH_SUBSCRIPTION["device_in_use"], details={"code": "push_device_in_use"}
            )
        row.user_id = self._user
        row.p256dh = data.keys.p256dh
        row.auth = data.keys.auth
        row.user_agent = data.user_agent
        row.failure_count = 0
        row.disabled_at = None
        await self._subs.flush()
        if taken_over:
            await self._written(
                row,
                AuditAction.UPDATE,
                copy.PUSH_SUBSCRIPTION["taken_over"],
                previous=previous_user,
            )
        return PushSubscriptionRead(id=row.id), False

    async def unsubscribe(self, data: PushSubscriptionDelete) -> None:
        """Turn off the caller's own device; an unknown endpoint, or one that is someone else's,
        is a no-op (nothing tells the caller it exists)."""
        row = await self._subs.by_endpoint(data.endpoint, lock=True)
        if row is None or row.user_id != self._user or row.disabled_at is not None:
            return
        row.disabled_at = clock.now()
        await self._subs.flush()
        await self._written(row, AuditAction.DELETE, copy.PUSH_SUBSCRIPTION["deleted"])

    async def _written(
        self,
        row: PushSubscription,
        action: AuditAction,
        summary: str,
        previous: uuid.UUID | None = None,
    ) -> None:
        await self._audit.record(
            self._ctx,
            action=action,
            subject_type=SUBJECT,
            subject_id=row.id,
            summary=summary,
            changes={
                "user_id": {
                    "from": None if previous is None else str(previous),
                    "to": str(row.user_id),
                }
            },
        )
        await self._events.append(
            self._ctx,
            type=EVENT_TYPES[action],
            subject_type=SUBJECT,
            subject_id=row.id,
            payload={"audience_user_ids": [str(row.user_id)]},
        )

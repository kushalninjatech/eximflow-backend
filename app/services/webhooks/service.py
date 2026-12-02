"""Webhook subscriptions and their delivery log (SET-19, ADR 0147).

A subscription is a URL, the events it wants, a signing secret (shown once, encrypted at rest)
and the role its payloads are seen through. Nobody sets up a subscription that sees more than they
do, and every event it names must be readable by its role. Deliveries are written by the fan-out
hook and sent by the outbox; this service lists them, redelivers on request and sends a test
event. Re-enabling a subscription that was turned off after failures resets its health.
"""

from __future__ import annotations

import uuid
from datetime import timedelta
from typing import Any

from app.core import clock, copy
from app.core.constants import AuditAction, Role
from app.core.diff import changes_between
from app.core.exceptions import (
    ConflictError,
    NotFoundError,
    PermissionDeniedError,
    UnprocessableError,
)
from app.core.http import ensure_version
from app.core.ids import new_id
from app.core.platform_constants import (
    MAX_WEBHOOK_SUBSCRIPTIONS,
    WebhookDeliveryStatus,
    WebhookDisabledReason,
    WebhookStatus,
    WebhookTrigger,
)
from app.core.tenancy import TenantContext
from app.core.webhook_delivery import UnsafeWebhookUrlError, check_url, new_secret, secret_hint
from app.core.webhook_events import BY_KEY, CATALOGUE, TEST_EVENT, envelope, readable, sample
from app.models.outbox import OutboxItem
from app.models.platform_access import WebhookDelivery, WebhookSubscription
from app.repositories.activity import AuditRepository, EventRepository
from app.repositories.platform_access import (
    CustomRoleRepository,
    WebhookDeliveryRepository,
    WebhookSubscriptionRepository,
)
from app.repositories.reliability import OutboxRepository
from app.schemas.auth import CurrentUser
from app.schemas.pagination import Page
from app.schemas.platform_access import (
    RoleRef,
    WebhookAttemptRead,
    WebhookDeliveryDetail,
    WebhookDeliveryRead,
    WebhookEventTypeRead,
    WebhookRotate,
    WebhookSubscriptionCreate,
    WebhookSubscriptionRead,
    WebhookSubscriptionSecret,
    WebhookSubscriptionUpdate,
)
from app.services.webhooks.support import (
    SUBJECT,
    delivery_status,
    enqueue_delivery,
    subscription_policy,
)

_URL_ERRORS = {
    "scheme": "hook_url_scheme",
    "credentials": "hook_url_credentials",
    "private": "hook_url_private",
    "invalid": "hook_url_invalid",
}
# Outbox statuses behind each delivery status filter.
_STATUS_FILTER: dict[WebhookDeliveryStatus, tuple[str, ...]] = {
    WebhookDeliveryStatus.PENDING: ("pending", "dispatching"),
    WebhookDeliveryStatus.RETRYING: ("pending", "dispatching"),
    WebhookDeliveryStatus.SUCCEEDED: ("sent",),
    WebhookDeliveryStatus.FAILED: ("failed",),
    WebhookDeliveryStatus.CANCELLED: ("cancelled",),
}


def event_catalogue() -> list[WebhookEventTypeRead]:
    return [
        WebhookEventTypeRead(
            key=spec.key,
            label=copy.WEBHOOK_EVENT_LABELS[spec.key],
            requires=spec.requires,
            sample=sample(spec),
        )
        for spec in CATALOGUE
    ]


class WebhookService:
    def __init__(
        self,
        ctx: TenantContext,
        subscriptions: WebhookSubscriptionRepository,
        deliveries: WebhookDeliveryRepository,
        roles: CustomRoleRepository,
        outbox: OutboxRepository,
        audit: AuditRepository,
        events: EventRepository,
        *,
        allow_private_targets: bool = False,
    ) -> None:
        self._ctx = ctx
        self._subs = subscriptions
        self._deliveries = deliveries
        self._roles = roles
        self._outbox = outbox
        self._audit = audit
        self._events = events
        self._allow_private = allow_private_targets

    # ------------------------------------------------------------ subscriptions

    async def list(
        self,
        *,
        include_archived: bool = False,
        cursor: str | None = None,
        limit: int | None = None,
    ) -> Page[WebhookSubscriptionRead]:
        rows, next_cursor = await self._subs.search(
            include_archived=include_archived, cursor=cursor, limit=limit
        )
        return Page(items=[await self._read(r) for r in rows], next_cursor=next_cursor)

    async def get(self, subscription_id: uuid.UUID) -> WebhookSubscriptionRead:
        return await self._read(await self._require(subscription_id))

    async def create(
        self, current: CurrentUser, data: WebhookSubscriptionCreate
    ) -> WebhookSubscriptionSecret:
        if await self._subs.count_live() >= MAX_WEBHOOK_SUBSCRIPTIONS:
            raise ConflictError(
                copy.PLATFORM_ACCESS["hook_limit"].format(limit=MAX_WEBHOOK_SUBSCRIPTIONS),
                details={"code": "webhook_limit"},
            )
        url = self._url(data.url)
        sub = WebhookSubscription(
            tenant_id=self._ctx.tenant_id,
            url=url,
            description=data.description,
            event_types=sorted(set(data.event_types)),
            role=data.role.value if data.role is not None else None,
            custom_role_id=data.custom_role_id,
            secret=new_secret(),
            status=WebhookStatus.ACTIVE.value,
            created_by=self._ctx.actor_id,
            updated_by=self._ctx.actor_id,
        )
        await self._check_access(current, sub)
        secret = sub.secret
        sub = await self._subs.add(sub)
        await self._log(
            sub,
            AuditAction.CREATE,
            copy.PLATFORM_ACCESS["hook_created"].format(url=url),
            "webhook_subscription.created",
            {"event_types": sub.event_types},
        )
        read = await self._read(sub)
        return WebhookSubscriptionSecret(**read.model_dump(), secret=secret)

    async def update(
        self,
        current: CurrentUser,
        subscription_id: uuid.UUID,
        data: WebhookSubscriptionUpdate,
        *,
        expected_version: int,
    ) -> WebhookSubscriptionRead:
        sub = await self._require(subscription_id, lock=True)
        ensure_version(expected_version, sub.version)
        self._ensure_live(sub)
        before = _snapshot(sub)
        if data.url is not None:
            sub.url = self._url(data.url)
        if "description" in data.model_fields_set:
            sub.description = data.description
        if data.event_types is not None:
            sub.event_types = sorted(set(data.event_types))
        if data.role is not None:
            sub.role, sub.custom_role_id = data.role.value, None
        elif data.custom_role_id is not None:
            sub.role, sub.custom_role_id = None, data.custom_role_id
        await self._check_access(current, sub)
        diff = changes_between(before, _snapshot(sub))
        if diff:
            sub.version += 1
            sub.updated_by = self._ctx.actor_id
            await self._subs.flush()
            await self._log(
                sub,
                AuditAction.UPDATE,
                copy.PLATFORM_ACCESS["hook_updated"].format(url=sub.url),
                "webhook_subscription.updated",
                {"fields": sorted(diff)},
                changes=diff,
            )
        await self._subs.refresh(sub)
        return await self._read(sub)

    async def archive(self, subscription_id: uuid.UUID) -> WebhookSubscriptionRead:
        """Stops it for good; queued deliveries are cancelled. The delivery log stays."""
        sub = await self._require(subscription_id, lock=True)
        if sub.archived_at is None:
            sub.archived_at = clock.now()
            sub.version += 1
            sub.updated_by = self._ctx.actor_id
            await self._subs.flush()
            await self._deliveries.cancel_pending(sub.id, reason="webhook_gone")
            await self._log(
                sub,
                AuditAction.ARCHIVE,
                copy.PLATFORM_ACCESS["hook_archived_log"].format(url=sub.url),
                "webhook_subscription.archived",
                {},
            )
            await self._subs.refresh(sub)
        return await self._read(sub)

    async def rotate_secret(
        self, subscription_id: uuid.UUID, data: WebhookRotate
    ) -> WebhookSubscriptionSecret:
        """A new signing secret; the old one keeps signing too (a second `v1,` signature) for
        `overlap_hours`, so the receiver can switch without rejecting deliveries."""
        sub = await self._require(subscription_id, lock=True)
        self._ensure_live(sub)
        now = clock.now()
        if data.overlap_hours > 0:
            sub.previous_secret = sub.secret
            sub.previous_secret_expires_at = now + timedelta(hours=data.overlap_hours)
        else:
            sub.previous_secret = None
            sub.previous_secret_expires_at = None
        secret = new_secret()
        sub.secret = secret
        sub.version += 1
        sub.updated_by = self._ctx.actor_id
        await self._subs.flush()
        await self._log(
            sub,
            AuditAction.UPDATE,
            copy.PLATFORM_ACCESS["hook_secret_rotated"].format(url=sub.url),
            "webhook_subscription.secret_rotated",
            {"overlap_hours": data.overlap_hours},
        )
        await self._subs.refresh(sub)
        read = await self._read(sub)
        return WebhookSubscriptionSecret(**read.model_dump(), secret=secret)

    async def set_enabled(
        self, subscription_id: uuid.UUID, *, enabled: bool
    ) -> WebhookSubscriptionRead:
        sub = await self._require(subscription_id, lock=True)
        self._ensure_live(sub)
        target = WebhookStatus.ACTIVE if enabled else WebhookStatus.DISABLED
        if sub.status != target.value:
            sub.status = target.value
            if enabled:
                sub.disabled_reason = None
                sub.disabled_at = None
                sub.consecutive_failures = 0
                sub.failing_since = None
            else:
                sub.disabled_reason = WebhookDisabledReason.MANUAL.value
                sub.disabled_at = clock.now()
                await self._deliveries.cancel_pending(sub.id, reason="webhook_disabled")
            sub.version += 1
            sub.updated_by = self._ctx.actor_id
            await self._subs.flush()
            key = "hook_enabled" if enabled else "hook_disabled_log"
            await self._log(
                sub,
                AuditAction.UPDATE,
                copy.PLATFORM_ACCESS[key].format(url=sub.url),
                "webhook_subscription.enabled" if enabled else "webhook_subscription.disabled",
                {"url": sub.url, "reason": None if enabled else WebhookDisabledReason.MANUAL.value},
            )
            await self._subs.refresh(sub)
        return await self._read(sub)

    async def send_test(self, subscription_id: uuid.UUID) -> WebhookDeliveryRead:
        """A `webhook.test` event, signed like any other: checks the endpoint and the secret."""
        sub = await self._require(subscription_id)
        self._ensure_sendable(sub)
        now = clock.now()
        event_id = new_id()
        delivery = await enqueue_delivery(
            self._ctx,
            self._deliveries,
            self._outbox,
            sub,
            event_id=event_id,
            event_type=TEST_EVENT,
            payload=envelope(
                event_id=event_id,
                event_type=TEST_EVENT,
                occurred_at=now,
                workspace_id=self._ctx.tenant_id,
                data={"object": {"type": "webhook_subscription", "id": str(sub.id)}},
            ),
            source=WebhookTrigger.TEST,
            now=now,
            requested_by=self._ctx.actor_id,
        )
        await self._log(
            sub,
            AuditAction.SEND,
            copy.PLATFORM_ACCESS["hook_test_queued"].format(url=sub.url),
            "webhook_subscription.test_queued",
            {"delivery_id": str(delivery.id)},
        )
        return await self._delivery_read(delivery)

    # ------------------------------------------------------------ deliveries

    async def deliveries(
        self,
        subscription_id: uuid.UUID,
        *,
        status: WebhookDeliveryStatus | None = None,
        cursor: str | None = None,
        limit: int | None = None,
    ) -> Page[WebhookDeliveryRead]:
        await self._require(subscription_id)
        rows, next_cursor = await self._deliveries.search(
            subscription_id,
            statuses=_STATUS_FILTER[status] if status else None,
            cursor=cursor,
            limit=limit,
        )
        items = await self._deliveries.outbox_items(
            [r.outbox_item_id for r in rows if r.outbox_item_id is not None]
        )
        reads = [
            _delivery_read(r, items.get(r.outbox_item_id) if r.outbox_item_id else None)
            for r in rows
        ]
        if status is WebhookDeliveryStatus.PENDING:
            reads = [r for r in reads if r.status is WebhookDeliveryStatus.PENDING]
        elif status is WebhookDeliveryStatus.RETRYING:
            reads = [r for r in reads if r.status is WebhookDeliveryStatus.RETRYING]
        return Page(items=reads, next_cursor=next_cursor)

    async def delivery(self, delivery_id: uuid.UUID) -> WebhookDeliveryDetail:
        row = await self._deliveries.get(delivery_id)
        if row is None:
            raise NotFoundError(copy.PLATFORM_ACCESS["hook_delivery_not_found"])
        read = await self._delivery_read(row)
        attempts = await self._deliveries.attempts(row.id)
        return WebhookDeliveryDetail(
            **read.model_dump(),
            payload=row.payload,
            attempt_log=[
                WebhookAttemptRead.model_validate(a, from_attributes=True) for a in attempts
            ],
        )

    async def redeliver(self, delivery_id: uuid.UUID) -> WebhookDeliveryRead:
        """Send the same event again (same `webhook-id`, so receivers can dedupe), as a new
        delivery with its own attempts."""
        original = await self._deliveries.get(delivery_id)
        if original is None:
            raise NotFoundError(copy.PLATFORM_ACCESS["hook_delivery_not_found"])
        sub = await self._require(original.subscription_id)
        self._ensure_sendable(sub)
        delivery = await enqueue_delivery(
            self._ctx,
            self._deliveries,
            self._outbox,
            sub,
            event_id=original.event_id,
            event_type=original.event_type,
            payload=dict(original.payload),
            source=WebhookTrigger.REDELIVERY,
            now=clock.now(),
            requested_by=self._ctx.actor_id,
            redelivery_of=original.id,
        )
        await self._log(
            sub,
            AuditAction.SEND,
            copy.PLATFORM_ACCESS["hook_redelivered"].format(event=original.event_type),
            "webhook_subscription.redelivery_queued",
            {"delivery_id": str(delivery.id), "redelivery_of": str(original.id)},
        )
        return await self._delivery_read(delivery)

    # ------------------------------------------------------------ helpers

    async def _require(
        self, subscription_id: uuid.UUID, *, lock: bool = False
    ) -> WebhookSubscription:
        sub = await (
            self._subs.get_locked(subscription_id) if lock else self._subs.get(subscription_id)
        )
        if sub is None:
            raise NotFoundError(copy.PLATFORM_ACCESS["hook_not_found"])
        return sub

    @staticmethod
    def _ensure_live(sub: WebhookSubscription) -> None:
        if sub.archived_at is not None:
            raise ConflictError(
                copy.PLATFORM_ACCESS["hook_archived"], details={"code": "webhook_archived"}
            )

    def _ensure_sendable(self, sub: WebhookSubscription) -> None:
        self._ensure_live(sub)
        if sub.status != WebhookStatus.ACTIVE.value:
            raise ConflictError(
                copy.PLATFORM_ACCESS["hook_disabled"], details={"code": "webhook_disabled"}
            )

    def _url(self, url: str) -> str:
        try:
            return check_url(url, allow_private=self._allow_private)
        except UnsafeWebhookUrlError as exc:
            raise UnprocessableError(
                copy.PLATFORM_ACCESS[_URL_ERRORS[exc.code]],
                details={"code": f"webhook_url_{exc.code}", "field": "url"},
            ) from None

    async def _check_access(self, current: CurrentUser, sub: WebhookSubscription) -> None:
        """The role exists, isn't wider than the person setting it, and can read every event."""
        if sub.custom_role_id is not None:
            role = await self._roles.get(sub.custom_role_id)
            if role is None:
                raise UnprocessableError(
                    copy.PLATFORM_ACCESS["role_not_found"],
                    details={"code": "role_not_found", "field": "custom_role_id"},
                )
            if role.archived_at is not None:
                raise ConflictError(
                    copy.PLATFORM_ACCESS["role_archived"], details={"code": "role_archived"}
                )
        policy = await subscription_policy(self._roles, sub)
        if not policy.is_within(current.policy):
            raise PermissionDeniedError(
                copy.PLATFORM_ACCESS["role_wider_than_you"],
                details={"code": "role_wider_than_you"},
            )
        for event_type in sub.event_types:
            spec = BY_KEY.get(event_type)
            if spec is None:
                raise UnprocessableError(
                    copy.PLATFORM_ACCESS["hook_event_unknown"].format(event=event_type[:60]),
                    details={"code": "unknown_event", "field": "event_types"},
                )
            if not readable(spec, policy):
                raise UnprocessableError(
                    copy.PLATFORM_ACCESS["hook_event_not_readable"].format(event=event_type),
                    details={"code": "event_not_readable", "field": "event_types"},
                )

    async def _read(self, sub: WebhookSubscription) -> WebhookSubscriptionRead:
        label = (
            copy.ROLE_LABELS.get(sub.role, sub.role)
            if sub.role is not None
            else await self._role_name(sub)
        )
        return WebhookSubscriptionRead(
            id=sub.id,
            url=sub.url,
            description=sub.description,
            event_types=list(sub.event_types),
            acts_as=RoleRef(
                role=Role(sub.role) if sub.role else None,
                custom_role_id=sub.custom_role_id,
                label=label,
            ),
            status=WebhookStatus(sub.status),
            disabled_reason=(
                WebhookDisabledReason(sub.disabled_reason) if sub.disabled_reason else None
            ),
            disabled_at=sub.disabled_at,
            consecutive_failures=sub.consecutive_failures,
            failing_since=sub.failing_since,
            last_success_at=sub.last_success_at,
            last_failure_at=sub.last_failure_at,
            secret_hint=secret_hint(sub.secret),
            previous_secret_expires_at=sub.previous_secret_expires_at,
            archived_at=sub.archived_at,
            version=sub.version,
            created_at=sub.created_at,
            updated_at=sub.updated_at,
        )

    async def _role_name(self, sub: WebhookSubscription) -> str:
        if sub.custom_role_id is None:
            return ""
        role = await self._roles.get(sub.custom_role_id)
        return role.name if role is not None else ""

    async def _delivery_read(self, row: WebhookDelivery) -> WebhookDeliveryRead:
        items = await self._deliveries.outbox_items(
            [row.outbox_item_id] if row.outbox_item_id else []
        )
        return _delivery_read(row, items.get(row.outbox_item_id) if row.outbox_item_id else None)

    async def _log(
        self,
        sub: WebhookSubscription,
        action: AuditAction,
        summary: str,
        event: str,
        payload: dict[str, Any],
        *,
        changes: dict[str, Any] | None = None,
    ) -> None:
        # Never the secret: the hint identifies it.
        await self._audit.record(
            self._ctx,
            action=action,
            subject_type=SUBJECT,
            subject_id=sub.id,
            summary=summary[:500],
            changes=changes,
        )
        await self._events.append(
            self._ctx, type=event, subject_type=SUBJECT, subject_id=sub.id, payload=payload
        )


def _delivery_read(row: WebhookDelivery, item: OutboxItem | None) -> WebhookDeliveryRead:
    status = delivery_status(item, row.attempts)
    return WebhookDeliveryRead(
        id=row.id,
        subscription_id=row.subscription_id,
        event_id=row.event_id,
        event_type=row.event_type,
        source=WebhookTrigger(row.source),
        status=status,
        attempts=row.attempts,
        next_attempt_at=(
            item.next_attempt_at
            if item is not None
            and status in (WebhookDeliveryStatus.PENDING, WebhookDeliveryStatus.RETRYING)
            else None
        ),
        last_attempt_at=row.last_attempt_at,
        last_status_code=row.last_status_code,
        last_error=row.last_error,
        delivered_at=row.delivered_at,
        redelivery_of_id=row.redelivery_of_id,
        created_at=row.created_at,
    )


def _snapshot(sub: WebhookSubscription) -> dict[str, Any]:
    return {
        "url": sub.url,
        "description": sub.description,
        "event_types": sorted(sub.event_types),
        "role": sub.role,
        "custom_role_id": str(sub.custom_role_id) if sub.custom_role_id else None,
    }

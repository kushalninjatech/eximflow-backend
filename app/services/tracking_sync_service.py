"""Getting tracking data in: signed webhooks first, polling as the fallback (ADR 0055).

Webhooks (`POST /api/v1/webhooks/tracking/{provider}`): the provider adapter verifies the signature
(401 otherwise), the delivery is recorded in the global `webhook_events` log under its notification
id with a row lock (a replay of a handled delivery is a `200 duplicate`), the tenants owning the
subscription are found through a SECURITY DEFINER lookup (tenant ids only), and each tenant's
subscriptions ingest the delivery in their own RLS transaction. Event rows are unique per provider
event id as well, so even a replay that slips past the log stores nothing twice.

Polling: beat fans out one task per tenant with due subscriptions; the worker claims them with a
lease (`FOR UPDATE SKIP LOCKED`), talks to the provider outside any transaction (register, fetch,
stop), then applies the result in a new transaction. Every webhook pushes the subscription's next
poll out by the poll interval, so polling only runs when webhooks go quiet.
"""

from __future__ import annotations

import hashlib
import uuid
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from datetime import datetime, timedelta

from app.clients.queue.base import TaskQueue
from app.clients.tracking.base import (
    SubscriptionRef,
    TrackingError,
    TrackingRejectedError,
    TrackingRequest,
    TrackingSnapshot,
    WebhookRejectedError,
    WebhookUpdate,
)
from app.clients.tracking.factory import TrackingProviders
from app.core import clock, copy
from app.core.constants import ActorType, TaskQueueName
from app.core.exceptions import BadRequestError, NotFoundError, UnauthorizedError
from app.core.integration_constants import WebhookEventStatus, WebhookSource
from app.core.logging import get_logger
from app.core.tenancy import TenantContext
from app.core.tracking_constants import (
    SubscriptionStatus,
    TrackingProviderName,
    TrackingRefType,
)
from app.db.session import SessionMaker, system_session
from app.models.tracking import TrackingSubscription
from app.repositories.integration import WebhookEventRepository
from app.repositories.tracking import TrackingSubscriptionRepository
from app.repositories.tracking_unit import TrackingUnit, tracking_unit
from app.services.tracking_service import IngestReport, TrackingService, TrackingSettings

log = get_logger("tracking")

POLL_TENANT_TASK = "eximflow.tracking.poll_tenant"
HANDLED = frozenset(
    {WebhookEventStatus.ENQUEUED, WebhookEventStatus.PROCESSED, WebhookEventStatus.IGNORED}
)
WEBHOOK_SOURCES: dict[str, WebhookSource] = {
    TrackingProviderName.TERMINAL49.value: WebhookSource.TERMINAL49,
    TrackingProviderName.DCSA.value: WebhookSource.DCSA,
    TrackingProviderName.FAKE.value: WebhookSource.FAKE_TRACKING,
}
MAX_BACKOFF = timedelta(hours=6)
BASE_BACKOFF = timedelta(minutes=5)

# Builds the tenant-scoped TrackingService on one unit of repositories (deps / workers).
type ServiceFactory = Callable[[TenantContext, TrackingUnit], TrackingService]


@dataclass(frozen=True)
class WebhookAck:
    status: str  # processed | ignored | duplicate


@dataclass
class PollReport:
    claimed: int = 0
    registered: int = 0
    fetched: int = 0
    stopped: int = 0
    failed: int = 0
    new_events: int = 0
    errors: list[str] = field(default_factory=list)


@dataclass(frozen=True)
class _Claimed:
    id: uuid.UUID
    shipment_id: uuid.UUID
    provider: str
    status: SubscriptionStatus
    ref: SubscriptionRef
    poll_failures: int


def system_context(tenant_id: uuid.UUID) -> TenantContext:
    return TenantContext(tenant_id=tenant_id, actor_type=ActorType.SYSTEM)


def backoff(failures: int, cap: timedelta) -> timedelta:
    delay: timedelta = BASE_BACKOFF * (2 ** max(0, min(failures, 20) - 1))
    return min(delay, cap, MAX_BACKOFF)


class TrackingSyncService:
    def __init__(
        self,
        sessions: SessionMaker,
        providers: TrackingProviders,
        *,
        settings: TrackingSettings,
        build: ServiceFactory,
    ) -> None:
        self._sessions = sessions
        self._providers = providers
        self._settings = settings
        self._build = build

    # ================================================================ webhooks

    async def webhook(
        self, provider_name: str, body: bytes, headers: Mapping[str, str]
    ) -> WebhookAck:
        provider = self._providers.get(provider_name)
        source = WEBHOOK_SOURCES.get(provider_name)
        if provider is None or source is None:
            raise NotFoundError(copy.TRACKING["provider_unknown"])
        try:
            provider.verify_webhook(body, headers)
        except WebhookRejectedError as exc:
            log.warning("tracking_webhook_rejected", provider=provider_name, reason=str(exc))
            raise UnauthorizedError(copy.TRACKING["webhook_invalid"]) from exc
        try:
            update = provider.parse_webhook(body)
        except ValueError as exc:
            raise BadRequestError(copy.TRACKING["webhook_unusable"]) from exc
        now = clock.now()
        async with system_session(self._sessions) as s:
            events = WebhookEventRepository(s)
            event, _ = await events.claim(
                source=source.value,
                event_id=update.notification_id[:255],
                event_type=update.event_name[:120],
                body_sha256=hashlib.sha256(body).hexdigest(),
                now=now,
            )
            if WebhookEventStatus(event.status) in HANDLED:
                return WebhookAck("duplicate")
            subs = TrackingSubscriptionRepository(s)
            tenants: list[uuid.UUID] = []
            for key in update.keys:
                for tenant_id in await subs.tenants_for_key(provider_name, key):
                    if tenant_id not in tenants:
                        tenants.append(tenant_id)
            handled = 0
            for tenant_id in tenants:
                handled += await self._webhook_for_tenant(tenant_id, provider_name, update)
            status = WebhookEventStatus.PROCESSED if handled else WebhookEventStatus.IGNORED
            await events.finish(event, status, now=clock.now(), error=None)
            return WebhookAck(status.value)

    async def _webhook_for_tenant(
        self, tenant_id: uuid.UUID, provider_name: str, update: WebhookUpdate
    ) -> int:
        ctx = system_context(tenant_id)
        async with tracking_unit(ctx, self._sessions) as u:
            service = self._build(ctx, u)
            repo = u.tracking.subscriptions
            subs = await repo.by_key(provider_name, list(update.keys))
            now = clock.now()
            for sub in subs:
                await service.ingest(sub, update.snapshot)
                sub.last_webhook_at = now
                if sub.status in (
                    SubscriptionStatus.STOPPED.value,
                    SubscriptionStatus.FAILED.value,
                ):
                    sub.next_poll_at = None
                elif sub.status != SubscriptionStatus.STOPPING.value:
                    # Webhooks are working: poll only if they go quiet (or the delivery was a hint).
                    sub.next_poll_at = (
                        now if update.needs_fetch else now + self._settings.poll_interval
                    )
            await repo.flush()
            return len(subs)

    # ================================================================ polling

    async def tenants_with_due_polls(self, *, now: datetime, max_tenants: int) -> list[uuid.UUID]:
        async with system_session(self._sessions) as s:
            return await TrackingSubscriptionRepository(s).tenants_with_due_polls(
                now=now, max_tenants=max_tenants
            )

    async def fan_out(self, queue: TaskQueue, *, max_tenants: int) -> int:
        tenants = await self.tenants_with_due_polls(now=clock.now(), max_tenants=max_tenants)
        for tenant_id in tenants:
            await queue.enqueue(
                POLL_TENANT_TASK, system_context(tenant_id), {}, queue=TaskQueueName.INTEGRATIONS
            )
        return len(tenants)

    async def poll_tenant(self, ctx: TenantContext) -> PollReport:
        report = PollReport()
        now = clock.now()
        async with tracking_unit(ctx, self._sessions) as u:
            rows = await u.tracking.subscriptions.claim_due(
                now=now, limit=self._settings.batch, lease=self._settings.lease
            )
            claimed = [self._claimed(r) for r in rows]
        report.claimed = len(claimed)
        for item in claimed:
            await self._work(ctx, item, report)
        return report

    @staticmethod
    def _claimed(row: TrackingSubscription) -> _Claimed:
        return _Claimed(
            id=row.id,
            shipment_id=row.shipment_id,
            provider=row.provider,
            status=SubscriptionStatus(row.status),
            ref=SubscriptionRef(
                ref_type=TrackingRefType(row.ref_type),
                ref_value=row.ref_value,
                carrier_scac=row.carrier_scac,
                external_id=row.external_id,
                external_ref=row.external_ref,
            ),
            poll_failures=row.poll_failures,
        )

    async def _work(self, ctx: TenantContext, item: _Claimed, report: PollReport) -> None:
        provider = self._providers.get(item.provider)
        if provider is None:
            await self._finish(ctx, item, error="provider not configured", final=False)
            report.failed += 1
            return
        # Step 2: talk to the provider, outside any transaction.
        ack = None
        snapshot: TrackingSnapshot | None = None
        try:
            if item.status is SubscriptionStatus.STOPPING:
                await provider.unsubscribe(item.ref)
            elif item.ref.external_id is None:
                ack = await provider.subscribe(
                    TrackingRequest(
                        ref_type=item.ref.ref_type,
                        ref_value=item.ref.ref_value,
                        carrier_scac=item.ref.carrier_scac,
                        client_ref=str(item.id),
                    )
                )
            else:
                snapshot = await provider.fetch(item.ref)
        except TrackingRejectedError as exc:
            await self._finish(ctx, item, error=str(exc), final=True)
            report.failed += 1
            return
        except TrackingError as exc:
            await self._finish(ctx, item, error=str(exc), final=False)
            report.failed += 1
            report.errors.append(str(exc)[:200])
            return
        # Step 3: apply the result in a new transaction.
        async with tracking_unit(ctx, self._sessions) as u:
            repo = u.tracking.subscriptions
            sub = await repo.get_for_shipment(item.shipment_id, item.id, lock=True)
            if sub is None:
                return
            now = clock.now()
            sub.poll_failures = 0
            sub.last_polled_at = now
            if item.status is SubscriptionStatus.STOPPING:
                if sub.status == SubscriptionStatus.STOPPING.value:
                    sub.status = SubscriptionStatus.STOPPED.value
                    sub.next_poll_at = None
                report.stopped += 1
            elif ack is not None:
                sub.external_id = ack.external_id[:128]
                if sub.status == SubscriptionStatus.PENDING.value:
                    sub.status = ack.status.value
                sub.failure_reason = (ack.failure_reason or "")[:300] or None
                sub.next_poll_at = (
                    None
                    if ack.status is SubscriptionStatus.FAILED
                    else now + self._settings.poll_interval
                )
                report.registered += 1
            elif snapshot is not None:
                ingest: IngestReport = await self._build(ctx, u).ingest(sub, snapshot)
                report.new_events += ingest.new_events
                report.fetched += 1
                if sub.status in (
                    SubscriptionStatus.STOPPED.value,
                    SubscriptionStatus.FAILED.value,
                ):
                    sub.next_poll_at = None
                elif sub.status != SubscriptionStatus.STOPPING.value:
                    sub.next_poll_at = now + self._settings.poll_interval
            await repo.flush()

    async def _finish(self, ctx: TenantContext, item: _Claimed, *, error: str, final: bool) -> None:
        async with tracking_unit(ctx, self._sessions) as u:
            repo = u.tracking.subscriptions
            sub = await repo.get_for_shipment(item.shipment_id, item.id, lock=True)
            if sub is None:
                return
            now = clock.now()
            sub.last_polled_at = now
            sub.failure_reason = error[:300]
            if final:
                sub.status = (
                    SubscriptionStatus.STOPPED.value
                    if item.status is SubscriptionStatus.STOPPING
                    else SubscriptionStatus.FAILED.value
                )
                sub.next_poll_at = None
            else:
                sub.poll_failures += 1
                sub.next_poll_at = now + backoff(sub.poll_failures, self._settings.poll_interval)
            await repo.flush()

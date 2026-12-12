"""Live tracking data access: subscriptions, events, vessel positions, shipment exceptions
(tenant-scoped through RLS; the two cross-tenant lookups return tenant ids only)."""

from __future__ import annotations

import builtins
import uuid
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Any

from sqlalchemy import exists, func, or_, select, text
from sqlalchemy.dialects.postgresql import distinct_on, insert
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.tracking_constants import (
    WORKER_SUBSCRIPTION_STATUSES,
    SubscriptionStatus,
)
from app.models.shipment import Shipment
from app.models.tenant import Tenant
from app.models.tracking import (
    ShipmentException,
    TrackingEvent,
    TrackingSubscription,
    VesselPositionRow,
)
from app.repositories.activity import AuditRepository, EventRepository
from app.repositories.base import BaseRepository
from app.repositories.party import ContactRepository
from app.repositories.reliability import TimerRepository


class TrackingSubscriptionRepository(BaseRepository[TrackingSubscription]):
    model = TrackingSubscription

    async def for_shipment(self, shipment_id: uuid.UUID) -> builtins.list[TrackingSubscription]:
        stmt = (
            select(TrackingSubscription)
            .where(TrackingSubscription.shipment_id == shipment_id)
            .order_by(TrackingSubscription.created_at, TrackingSubscription.id)
        )
        return list((await self.db.execute(stmt)).scalars())

    async def get_for_shipment(
        self, shipment_id: uuid.UUID, subscription_id: uuid.UUID, *, lock: bool = False
    ) -> TrackingSubscription | None:
        stmt = select(TrackingSubscription).where(
            TrackingSubscription.id == subscription_id,
            TrackingSubscription.shipment_id == shipment_id,
        )
        if lock:
            stmt = stmt.with_for_update().execution_options(populate_existing=True)
        return (await self.db.execute(stmt)).scalar_one_or_none()

    async def find(
        self, shipment_id: uuid.UUID, provider: str, ref_type: str, ref_value: str
    ) -> TrackingSubscription | None:
        stmt = select(TrackingSubscription).where(
            TrackingSubscription.shipment_id == shipment_id,
            TrackingSubscription.provider == provider,
            TrackingSubscription.ref_type == ref_type,
            TrackingSubscription.ref_value == ref_value,
        )
        return (await self.db.execute(stmt)).scalar_one_or_none()

    async def by_key(
        self, provider: str, keys: Sequence[str]
    ) -> builtins.list[TrackingSubscription]:
        """Live subscriptions a webhook is about (by the provider's request or shipment id),
        locked so concurrent deliveries for one subscription serialise."""
        if not keys:
            return []
        stmt = (
            select(TrackingSubscription)
            .where(
                TrackingSubscription.provider == provider,
                TrackingSubscription.status != SubscriptionStatus.STOPPED.value,
                or_(
                    TrackingSubscription.external_id.in_(list(keys)),
                    TrackingSubscription.external_ref.in_(list(keys)),
                ),
            )
            .order_by(TrackingSubscription.id)
            .with_for_update()
        )
        return list((await self.db.execute(stmt)).scalars())

    async def claim_due(
        self, *, now: datetime, limit: int, lease: timedelta
    ) -> builtins.list[TrackingSubscription]:
        """Due work for the worker (register, poll, stop). Takes a lease so another worker (or a
        crash) doesn't pick the same subscription before `now + lease`."""
        stmt = (
            select(TrackingSubscription)
            .where(
                TrackingSubscription.status.in_([s.value for s in WORKER_SUBSCRIPTION_STATUSES]),
                TrackingSubscription.next_poll_at.is_not(None),
                TrackingSubscription.next_poll_at <= now,
                # --- #730 platform holds (ADR 0761): a held workspace's carriers aren't polled;
                # its subscriptions keep their past-due `next_poll_at` until the hold is released.
                ~exists().where(
                    Tenant.id == TrackingSubscription.tenant_id,
                    Tenant.platform_hold.is_not(None),
                ),
            )
            .order_by(TrackingSubscription.next_poll_at, TrackingSubscription.id)
            .limit(limit)
            .with_for_update(skip_locked=True)
        )
        rows = list((await self.db.execute(stmt)).scalars())
        for row in rows:
            row.next_poll_at = now + lease
        await self.db.flush()
        return rows

    async def tenants_with_due_polls(
        self, *, now: datetime, max_tenants: int
    ) -> builtins.list[uuid.UUID]:
        rows = await self.db.execute(
            text("SELECT due_tracking_poll_tenants(:at, :n)"), {"at": now, "n": max_tenants}
        )
        return [r[0] for r in rows]

    async def tenants_for_key(self, provider: str, key: str) -> builtins.list[uuid.UUID]:
        rows = await self.db.execute(
            text("SELECT tenants_for_tracking_key(:p, :k)"), {"p": provider, "k": key}
        )
        return [r[0] for r in rows]


class TrackingEventRepository(BaseRepository[TrackingEvent]):
    model = TrackingEvent

    async def insert_new(self, rows: Sequence[dict[str, Any]]) -> set[str]:
        """Insert events not stored yet; returns the provider event ids that were new."""
        if not rows:
            return set()
        stmt = (
            insert(TrackingEvent)
            .values(list(rows))
            .on_conflict_do_nothing(
                index_elements=["tenant_id", "shipment_id", "provider", "provider_event_id"]
            )
            .returning(TrackingEvent.provider_event_id)
        )
        return {r[0] for r in await self.db.execute(stmt)}

    async def for_shipment(self, shipment_id: uuid.UUID) -> builtins.list[TrackingEvent]:
        """In the order they were received (estimates: the last one received wins)."""
        stmt = (
            select(TrackingEvent)
            .where(TrackingEvent.shipment_id == shipment_id)
            .order_by(TrackingEvent.received_at, TrackingEvent.id)
        )
        return list((await self.db.execute(stmt)).scalars())

    async def latest_for_shipments(
        self, shipment_ids: Sequence[uuid.UUID]
    ) -> dict[uuid.UUID, TrackingEvent]:
        """The latest actual event per shipment (by event time), for the map."""
        if not shipment_ids:
            return {}
        stmt = (
            select(TrackingEvent)
            .where(
                TrackingEvent.shipment_id.in_(list(shipment_ids)),
                TrackingEvent.classifier == "ACT",
            )
            .ext(distinct_on(TrackingEvent.shipment_id))
            .order_by(TrackingEvent.shipment_id, TrackingEvent.event_at.desc(), TrackingEvent.id)
        )
        return {e.shipment_id: e for e in (await self.db.execute(stmt)).scalars()}


class VesselPositionRepository(BaseRepository[VesselPositionRow]):
    model = VesselPositionRow

    async def insert_new(self, rows: Sequence[dict[str, Any]]) -> int:
        if not rows:
            return 0
        stmt = (
            insert(VesselPositionRow)
            .values(list(rows))
            .on_conflict_do_nothing(index_elements=["shipment_id", "vessel_key", "position_at"])
            .returning(VesselPositionRow.id)
        )
        return len((await self.db.execute(stmt)).all())

    async def latest_for_shipments(
        self, shipment_ids: Sequence[uuid.UUID]
    ) -> dict[uuid.UUID, VesselPositionRow]:
        if not shipment_ids:
            return {}
        stmt = (
            select(VesselPositionRow)
            .where(VesselPositionRow.shipment_id.in_(list(shipment_ids)))
            .ext(distinct_on(VesselPositionRow.shipment_id))
            .order_by(
                VesselPositionRow.shipment_id,
                VesselPositionRow.position_at.desc(),
                VesselPositionRow.id,
            )
        )
        return {p.shipment_id: p for p in (await self.db.execute(stmt)).scalars()}

    async def recent_for_shipment(
        self, shipment_id: uuid.UUID, *, limit: int = 50
    ) -> builtins.list[VesselPositionRow]:
        stmt = (
            select(VesselPositionRow)
            .where(VesselPositionRow.shipment_id == shipment_id)
            .order_by(VesselPositionRow.position_at.desc(), VesselPositionRow.id)
            .limit(limit)
        )
        return list((await self.db.execute(stmt)).scalars())


class ShipmentExceptionRepository(BaseRepository[ShipmentException]):
    model = ShipmentException

    async def for_shipment(self, shipment_id: uuid.UUID) -> builtins.list[ShipmentException]:
        stmt = (
            select(ShipmentException)
            .where(ShipmentException.shipment_id == shipment_id)
            .order_by(ShipmentException.created_at.desc(), ShipmentException.id)
        )
        return list((await self.db.execute(stmt)).scalars())

    async def page_all(
        self,
        *,
        status: str | None,
        shipment_id: uuid.UUID | None,
        cursor: str | None,
        limit: int | None,
    ) -> tuple[builtins.list[ShipmentException], str | None, dict[uuid.UUID, str]]:
        """Exceptions of live shipments, newest first, with each shipment's ref (two queries
        however long the page)."""
        stmt = select(ShipmentException).join(
            Shipment, Shipment.id == ShipmentException.shipment_id
        )
        stmt = stmt.where(Shipment.archived_at.is_(None))
        if status is not None:
            stmt = stmt.where(ShipmentException.status == status)
        if shipment_id is not None:
            stmt = stmt.where(ShipmentException.shipment_id == shipment_id)
        rows, next_cursor = await self.page(
            stmt,
            sort=[ShipmentException.created_at, ShipmentException.id],
            cursor=cursor,
            limit=limit,
            descending=True,
        )
        ids = {r.shipment_id for r in rows}
        refs: dict[uuid.UUID, str] = {}
        if ids:
            found = await self.db.execute(
                select(Shipment.id, Shipment.ref).where(Shipment.id.in_(ids))
            )
            refs = {sid: ref for sid, ref in found.all()}
        return rows, next_cursor, refs

    async def get_for_shipment(
        self, shipment_id: uuid.UUID, exception_id: uuid.UUID, *, lock: bool = False
    ) -> ShipmentException | None:
        stmt = select(ShipmentException).where(
            ShipmentException.id == exception_id, ShipmentException.shipment_id == shipment_id
        )
        if lock:
            stmt = stmt.with_for_update().execution_options(populate_existing=True)
        return (await self.db.execute(stmt)).scalar_one_or_none()

    async def by_dedupe_key(self, key: str) -> ShipmentException | None:
        stmt = select(ShipmentException).where(ShipmentException.dedupe_key == key)
        return (await self.db.execute(stmt)).scalar_one_or_none()

    async def count_open(self, shipment_id: uuid.UUID) -> int:
        stmt = select(func.count()).where(
            ShipmentException.shipment_id == shipment_id, ShipmentException.status == "open"
        )
        return int((await self.db.execute(stmt)).scalar_one())


@dataclass(frozen=True)
class TrackingRepositories:
    subscriptions: TrackingSubscriptionRepository
    events: TrackingEventRepository
    positions: VesselPositionRepository
    exceptions: ShipmentExceptionRepository
    timers: TimerRepository
    contacts: ContactRepository
    audit: AuditRepository
    activity: EventRepository

    @classmethod
    def from_session(cls, db: AsyncSession) -> TrackingRepositories:
        return cls(
            subscriptions=TrackingSubscriptionRepository(db),
            events=TrackingEventRepository(db),
            positions=VesselPositionRepository(db),
            exceptions=ShipmentExceptionRepository(db),
            timers=TimerRepository(db),
            contacts=ContactRepository(db),
            audit=AuditRepository(db),
            activity=EventRepository(db),
        )

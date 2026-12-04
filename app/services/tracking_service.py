"""Live tracking ("Live tracking", BUILD_PROMPT §8.9, ADR 0055-0056).

- Subscriptions: a shipment's container, booking or BL number at a provider. Subscribing only
  records the wish; the worker registers it with the provider (no provider calls from requests,
  CLAUDE.md rule 4).
- `ingest`: one provider snapshot (webhook or poll) into one tenant transaction: store new events
  (idempotent per provider event id), then work out what they mean (pure `analysis` and
  `free_time`) and send it to `ShipmentCoordinator` as proposals: milestones (from which the
  coordinator derives the operations track, through its guards: ADR 0071), the new schedule, tasks
  for alerts. Significant changes are drafted as buyer updates through `ApprovalService.propose`.
  Free-time alert timers are re-planned.
"""

from __future__ import annotations

import builtins
import uuid
from collections.abc import Collection, Sequence
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta
from decimal import Decimal
from typing import Any, Protocol

from pydantic import JsonValue, ValidationError

from app.clients.tracking.base import ProviderEvent, TrackingSnapshot
from app.clients.tracking.factory import TrackingProviders
from app.core import clock, copy
from app.core.ai_features import AIFeature, AIMode
from app.core.approval_constants import ActionType, AutomationKey
from app.core.constants import AuditAction, Channel, TimerStatus, TradeDirection
from app.core.exceptions import AppError, BadRequestError, ConflictError, NotFoundError
from app.core.ids import new_id
from app.core.logging import get_logger
from app.core.provenance import ContentProvenance, Provenance
from app.core.shadow import ShadowJob
from app.core.shipment_constants import (
    PARALLEL_TRACKS,
    TERMINAL_STATUSES,
    MilestoneCode,
    MilestoneSource,
    OpsState,
    TaskSource,
    Track,
)
from app.core.shipment_status import TrackSnapshot, at_least, snapshot_of
from app.core.tenancy import TenantContext
from app.core.tracking_constants import (
    BUYER_UPDATE_ALERTS,
    TASK_ALERTS,
    EmptyIndicator,
    EventClassifier,
    FreeTimeKind,
    FreightQuoteStatus,
    LocationRole,
    SubscriptionStatus,
    TrackingAlertKind,
    TrackingRefType,
    TrackingTimerKind,
)
from app.models.freight import FreightQuote
from app.models.party import Contact
from app.models.shipment import Booking, Shipment
from app.models.tracking import TrackingEvent, TrackingSubscription, VesselPositionRow
from app.repositories.ai_feature import AIFeatureSettingRepository
from app.repositories.freight import FreightQuoteRepository, QuoteFilters
from app.repositories.shipment import ShipmentRepositories
from app.repositories.tracking import TrackingRepositories
from app.schemas.approval import ProposalCreate
from app.schemas.shipment import MilestoneRecord, TaskCreate
from app.schemas.tracking import (
    FreeTimeRead,
    MoneyOut,
    ShipmentTracking,
    TrackingEventRead,
    TrackingMapEvent,
    TrackingMapPosition,
    TrackingSubscribe,
    TrackingSubscriptionRead,
    VesselPositionRead,
)
from app.services import ai_usage_emitters as emit
from app.services.ai_feature_service import feature_mode
from app.services.ai_usage_service import UsageMeter
from app.services.approval_service import ApprovalService
from app.services.shadow.dry_runs import buyer_update_enricher, run_dry
from app.services.shipments.coordinator import DEAD_BOOKING_STATUSES, ShipmentCoordinator
from app.services.shipments.proposals import (
    MilestoneRecorded,
    ScheduleUpdated,
    TaskAdded,
)
from app.services.tracking.analysis import (
    Alert,
    ShipmentView,
    Thresholds,
    TrackedEvent,
    detect_alerts,
    milestones_from,
    resolve_role,
    schedule_from,
)
from app.services.tracking.free_time import (
    FreeTimeClock,
    PlannedFreeTimeAlert,
    free_time_clocks,
    governing_clock,
    plan_free_time_alerts,
)
from app.services.tracking.free_time_cost import Amount, clock_cost, total_cost
from app.validators.locode import validate_locode

log = get_logger("tracking")

SUBJECT = "shipment"
SUBSCRIPTION_SUBJECT = "tracking_subscription"
# An "actual" time further ahead than this is treated as bad data and not recorded.
FUTURE_TOLERANCE = timedelta(hours=1)


@dataclass(frozen=True)
class TrackingSettings:
    poll_interval: timedelta = timedelta(hours=6)
    lease: timedelta = timedelta(minutes=15)
    batch: int = 25
    thresholds: Thresholds = field(default_factory=Thresholds)


@dataclass
class IngestReport:
    new_events: int = 0
    positions: int = 0
    milestones: int = 0
    # Status tracks the new facts moved ("ops:sailed", "regulatory:post_shipment" ...).
    transitions: list[str] = field(default_factory=list)
    alerts: list[str] = field(default_factory=list)
    drafts: int = 0


class AlertExceptionHook(Protocol):
    """Opens an exception plan when tracking shows the plan broke (rolled container)."""

    async def open_for_alert(
        self, shipment: Shipment, alert: Alert, view: ShipmentView
    ) -> None: ...


def to_tracked(row: TrackingEvent) -> TrackedEvent:
    return TrackedEvent(
        key=row.provider_event_id,
        event_code=row.event_code,
        classifier=EventClassifier(row.classifier),
        event_at=row.event_at,
        role=LocationRole(row.location_role),
        location=row.location_unlocode,
        vessel_name=row.vessel_name,
        vessel_imo=row.vessel_imo,
        voyage_no=row.voyage_no,
        container_number=row.container_number,
        empty=EmptyIndicator(row.empty_indicator) if row.empty_indicator else None,
    )


def _date_text(value: datetime | None) -> str:
    return value.strftime("%d %b %Y") if value is not None else copy.BUYER_UPDATES["unknown"]


def _subscription_read(row: TrackingSubscription) -> TrackingSubscriptionRead:
    read = TrackingSubscriptionRead.model_validate(row)
    read.status_label = copy.TRACKING_STATUS_LABELS.get(read.status.value, read.status.value)
    return read


def _position_read(row: VesselPositionRow) -> VesselPositionRead:
    return VesselPositionRead(
        vessel_name=row.vessel_name,
        vessel_imo=row.vessel_imo,
        latitude=float(row.latitude),
        longitude=float(row.longitude),
        speed_knots=float(row.speed_knots) if row.speed_knots is not None else None,
        heading_degrees=row.heading_degrees,
        position_at=row.position_at,
    )


def _money_out(value: Amount | None) -> MoneyOut | None:
    return MoneyOut(amount=value.amount, currency=value.currency) if value else None


def _free_time_read(
    clock_: FreeTimeClock, now: datetime, per_diem: Amount | None = None
) -> FreeTimeRead:
    cost = clock_cost(clock_, now, per_diem)
    return FreeTimeRead(
        kind=clock_.kind,
        container_number=clock_.container_number,
        starts_at=clock_.starts_at,
        last_free_day=clock_.last_free_day,
        expires_at=clock_.expires_at,
        stopped_at=clock_.stopped_at,
        running=clock_.running,
        days_left=clock_.days_left(now),
        free_days=clock_.free_days,
        days_over=cost.days_over,
        per_diem=_money_out(cost.per_diem),
        cost_so_far=_money_out(cost.cost_so_far),
    )


def _lfds(subscriptions: Sequence[TrackingSubscription]) -> dict[str, date]:
    out: dict[str, date] = {}
    for sub in subscriptions:
        for number, raw in (sub.last_free_days or {}).items():
            try:
                out[number] = date.fromisoformat(str(raw))
            except ValueError:
                continue
    return out


def _valid_locode(value: str | None) -> str | None:
    if value is None:
        return None
    result = validate_locode(value)
    return result.value if result.ok else None


class TrackingService:
    def __init__(
        self,
        ctx: TenantContext,
        repos: TrackingRepositories,
        shipments: ShipmentRepositories,
        *,
        approvals: ApprovalService | None = None,
        providers: TrackingProviders | None = None,
        settings: TrackingSettings | None = None,
        exceptions: AlertExceptionHook | None = None,
        features: AIFeatureSettingRepository | None = None,
    ) -> None:
        self._ctx = ctx
        # Live tracking automations (ADR 0080): read on ingest; None means always on (tests).
        self._features = features
        self._r = repos
        self._s = shipments
        self._approvals = approvals
        self._providers = providers
        self._settings = settings or TrackingSettings()
        self._exceptions = exceptions
        self._coordinator = ShipmentCoordinator(ctx, shipments)

    # ================================================================ subscriptions (API)

    async def subscribe(
        self, shipment_id: uuid.UUID, data: TrackingSubscribe
    ) -> TrackingSubscriptionRead:
        shipment = await self._shipment(shipment_id)
        if shipment.status in TERMINAL_STATUSES:
            raise ConflictError(copy.SHIPMENT["closed"], details={"code": "shipment_closed"})
        provider = data.provider.value if data.provider else self._default_provider()
        if self._providers is None or self._providers.get(provider) is None:
            raise BadRequestError(copy.TRACKING["provider_unknown"], details={"provider": provider})
        container_id = data.container_id
        if container_id is not None:
            container = await self._s.containers.get_for_shipment(shipment.id, container_id)
            if container is None:
                raise NotFoundError(copy.TRACKING["container_not_on_shipment"])
        elif data.ref_type is TrackingRefType.CONTAINER:
            for c in await self._s.containers.for_shipment(shipment.id):
                if c.container_number == data.ref_value:
                    container_id = c.id
        now = clock.now()
        existing = await self._r.subscriptions.find(
            shipment.id, provider, data.ref_type.value, data.ref_value
        )
        if existing is not None:
            if existing.status in (
                SubscriptionStatus.STOPPED.value,
                SubscriptionStatus.FAILED.value,
            ):
                # Re-subscribing starts over at the provider.
                existing.status = SubscriptionStatus.PENDING.value
                existing.external_id = None
                existing.external_ref = None
                existing.failure_reason = None
                existing.next_poll_at = now
                existing.poll_failures = 0
            elif existing.status == SubscriptionStatus.STOPPING.value:
                existing.status = (
                    SubscriptionStatus.ACTIVE.value
                    if existing.external_id
                    else SubscriptionStatus.PENDING.value
                )
                existing.next_poll_at = now
            existing.carrier_scac = data.carrier_scac or existing.carrier_scac
            existing.container_id = container_id or existing.container_id
            existing.updated_by = self._ctx.actor_id
            await self._r.subscriptions.flush()
            row = existing
        else:
            row = await self._r.subscriptions.add(
                TrackingSubscription(
                    tenant_id=self._ctx.tenant_id,
                    shipment_id=shipment.id,
                    container_id=container_id,
                    provider=provider,
                    ref_type=data.ref_type.value,
                    ref_value=data.ref_value,
                    carrier_scac=data.carrier_scac,
                    status=SubscriptionStatus.PENDING.value,
                    next_poll_at=now,
                    last_free_days={},
                    created_by=self._ctx.actor_id,
                    updated_by=self._ctx.actor_id,
                )
            )
        await self._record(row, AuditAction.CREATE, "tracking.subscribed")
        await self._r.subscriptions.refresh(row)
        return _subscription_read(row)

    async def unsubscribe(
        self, shipment_id: uuid.UUID, subscription_id: uuid.UUID
    ) -> TrackingSubscriptionRead:
        await self._shipment(shipment_id)
        row = await self._r.subscriptions.get_for_shipment(shipment_id, subscription_id, lock=True)
        if row is None:
            raise NotFoundError(copy.TRACKING["subscription_not_found"])
        if row.status in (SubscriptionStatus.STOPPED.value, SubscriptionStatus.STOPPING.value):
            return _subscription_read(row)
        if row.external_id is None:
            # Never registered with the provider: nothing to tell it.
            row.status = SubscriptionStatus.STOPPED.value
            row.next_poll_at = None
        else:
            row.status = SubscriptionStatus.STOPPING.value
            row.next_poll_at = clock.now()
        row.updated_by = self._ctx.actor_id
        await self._r.subscriptions.flush()
        await self._record(row, AuditAction.UPDATE, "tracking.unsubscribed")
        await self._r.subscriptions.refresh(row)
        return _subscription_read(row)

    async def list_subscriptions(
        self, shipment_id: uuid.UUID
    ) -> builtins.list[TrackingSubscriptionRead]:
        await self._shipment(shipment_id)
        return [
            _subscription_read(r) for r in await self._r.subscriptions.for_shipment(shipment_id)
        ]

    async def tracking(self, shipment_id: uuid.UUID) -> ShipmentTracking:
        shipment = await self._shipment(shipment_id)
        subs = await self._r.subscriptions.for_shipment(shipment.id)
        rows = await self._r.events.for_shipment(shipment.id)
        positions = await self._r.positions.recent_for_shipment(shipment.id)
        booking = await self._s.bookings.current_for(shipment.id)
        now = clock.now()
        quote = await self._selected_quote(shipment.id)
        clocks = free_time_clocks(
            [to_tracked(r) for r in rows],
            free_days_destination=self._free_days(booking),
            provider_last_free_days=_lfds(subs),
            free_days_origin=self._free_days_origin(booking, quote),
        )
        per_diem = self._per_diem(quote)
        governing = governing_clock(clocks)
        events = sorted(rows, key=lambda r: (r.event_at, r.received_at))
        return ShipmentTracking(
            shipment_id=shipment.id,
            ref=shipment.ref,
            etd=shipment.etd,
            eta=shipment.eta,
            baseline_eta=shipment.baseline_eta,
            delay_hours=shipment.tracking_delay_hours,
            subscriptions=[_subscription_read(s) for s in subs],
            events=[self._event_read(r) for r in events],
            latest_position=_position_read(positions[0]) if positions else None,
            positions=[_position_read(p) for p in positions],
            free_time=[_free_time_read(c, now, per_diem) for c in clocks],
            free_time_ends=_free_time_read(governing, now, per_diem) if governing else None,
            open_exceptions=await self._r.exceptions.count_open(shipment.id),
            free_time_cost_total=_money_out(
                total_cost(clock_cost(c, now, per_diem) for c in clocks)
            ),
        )

    async def map_overlay(
        self, shipment_ids: Sequence[uuid.UUID]
    ) -> dict[uuid.UUID, tuple[TrackingMapPosition | None, TrackingMapEvent | None]]:
        positions = await self._r.positions.latest_for_shipments(shipment_ids)
        events = await self._r.events.latest_for_shipments(shipment_ids)
        out: dict[uuid.UUID, tuple[TrackingMapPosition | None, TrackingMapEvent | None]] = {}
        for sid in shipment_ids:
            p, e = positions.get(sid), events.get(sid)
            if p is None and e is None:
                continue
            out[sid] = (
                TrackingMapPosition(
                    latitude=float(p.latitude),
                    longitude=float(p.longitude),
                    position_at=p.position_at,
                    vessel_name=p.vessel_name,
                )
                if p
                else None,
                TrackingMapEvent(
                    event_code=e.event_code,
                    label=copy.TRACKING_EVENT_LABELS.get(e.event_code, e.event_code),
                    event_at=e.event_at,
                    location_unlocode=e.location_unlocode,
                    vessel_name=e.vessel_name,
                )
                if e
                else None,
            )
        return out

    # ================================================================ ingest

    async def ingest(self, sub: TrackingSubscription, snapshot: TrackingSnapshot) -> IngestReport:
        """Apply one snapshot for one subscription, in the caller's tenant transaction."""
        report = IngestReport()
        now = clock.now()
        shipment = await self._s.shipments.get_live(sub.shipment_id)
        if shipment is None:
            return report
        if sub.status not in (SubscriptionStatus.STOPPING.value, SubscriptionStatus.STOPPED.value):
            sub.status = snapshot.status.value
            sub.failure_reason = (snapshot.failure_reason or "")[:300] or None
        if snapshot.external_ref:
            sub.external_ref = snapshot.external_ref[:128]
        lfds_changed = self._merge_lfds(sub, snapshot)

        rows = await self._event_rows(sub, shipment, snapshot.events, now)
        new_keys = await self._r.events.insert_new(rows)
        report.new_events = len(new_keys)
        report.positions = await self._r.positions.insert_new(
            self._position_rows(sub, shipment, snapshot)
        )
        if new_keys:
            sub.last_event_at = now
        await self._r.subscriptions.flush()
        if not new_keys and not lfds_changed:
            return report
        mode = AIMode.ON
        if self._features is not None:
            mode = await feature_mode(self._features, AIFeature.LIVE_TRACKING)
        if mode is AIMode.OFF:
            # Turned off: the events are stored and shown on the shipment; nothing is applied,
            # alerted or drafted. A person records milestones and dates by hand.
            return report
        if shipment.status in TERMINAL_STATUSES:
            return report
        if mode is AIMode.SHADOW:
            # Shadow (ADR 0212): staff see what they see with it off, and nothing is metered.
            # The automations run in a dry run; the buyer updates they would have drafted become
            # shadow runs.
            await self._apply_in_shadow(shipment, new_keys, now=now)
            return report
        await self._meter_containers(sub, shipment.id, snapshot)
        await self._apply(shipment, new_keys, report, now=now)
        return report

    async def _apply_in_shadow(
        self, shipment: Shipment, new_keys: Collection[str], *, now: datetime
    ) -> None:
        db = self._r.events.db
        saved_approvals, saved_exceptions = self._approvals, self._exceptions

        async def apply(approvals: ApprovalService) -> None:
            self._approvals, self._exceptions = approvals, None
            await self._apply(shipment, new_keys, IngestReport(), now=now)

        try:
            await run_dry(
                self._ctx, db, ShadowJob.BUYER_UPDATES, apply, enrich=buyer_update_enricher()
            )
        finally:
            self._approvals, self._exceptions = saved_approvals, saved_exceptions

    async def _apply(
        self,
        shipment: Shipment,
        new_keys: Collection[str],
        report: IngestReport,
        *,
        now: datetime,
    ) -> None:
        """Work out what the new events mean and apply it (the Live tracking automations)."""
        stored = await self._r.events.for_shipment(shipment.id)
        tracked = [to_tracked(r) for r in stored]
        before = [t for t in tracked if t.key not in new_keys]
        new = [t for t in tracked if t.key in new_keys]
        booking = await self._s.bookings.current_for(shipment.id)
        view = self._view(shipment, booking)

        alerts = detect_alerts(view, before, new, now=now, thresholds=self._settings.thresholds)
        states = snapshot_of(shipment)
        report.milestones = await self._apply_milestones(shipment, tracked, now=now)
        await self._apply_schedule(shipment, tracked)
        alerts.extend(await self._track_moves(shipment, states, report))
        for alert in alerts:
            if await self._raise(shipment, alert, now=now):
                report.alerts.append(alert.kind.value)
                if alert.kind in BUYER_UPDATE_ALERTS and await self._draft_buyer_update(
                    shipment, alert
                ):
                    report.drafts += 1
                if alert.kind is TrackingAlertKind.ROLLED and self._exceptions is not None:
                    await self._exceptions.open_for_alert(shipment, alert, view)
        await self.plan_free_time(shipment, now=now)

    async def _meter_containers(
        self, sub: TrackingSubscription, shipment_id: uuid.UUID, snapshot: TrackingSnapshot
    ) -> None:
        """Live tracking applies this update: each container it is about counts once per month
        on the `tracked_containers` meter (ADR 0214), in the ingest transaction."""
        containers = {e.container_number for e in snapshot.events if e.container_number}
        containers |= {f.container_number for f in snapshot.free_time if f.container_number}
        if not containers and sub.ref_type == TrackingRefType.CONTAINER.value:
            containers = {sub.ref_value}
        if containers:
            await emit.tracked_containers(
                UsageMeter.on(self._ctx, self._r.subscriptions.db),
                shipment_id=shipment_id,
                containers=containers,
            )

    def _merge_lfds(self, sub: TrackingSubscription, snapshot: TrackingSnapshot) -> bool:
        if not snapshot.free_time:
            return False
        current = dict(sub.last_free_days or {})
        for ft in snapshot.free_time:
            if ft.pickup_last_free_day is not None:
                current[ft.container_number.upper()] = ft.pickup_last_free_day.isoformat()
        if current == (sub.last_free_days or {}):
            return False
        sub.last_free_days = current
        return True

    async def _event_rows(
        self,
        sub: TrackingSubscription,
        shipment: Shipment,
        events: Sequence[ProviderEvent],
        now: datetime,
    ) -> builtins.list[dict[str, Any]]:
        containers = {
            c.container_number: c.id
            for c in await self._s.containers.for_shipment(shipment.id)
            if c.container_number
        }
        rows: list[dict[str, Any]] = []
        seen: set[str] = set()
        for e in events:
            key = e.provider_event_id[:255]
            if key in seen:
                continue
            seen.add(key)
            number = e.container_number.upper().replace(" ", "") if e.container_number else None
            if number is not None and len(number) > 11:
                number = None
            locode = _valid_locode(e.location_unlocode)
            rows.append(
                {
                    "id": new_id(),
                    "tenant_id": self._ctx.tenant_id,
                    "shipment_id": shipment.id,
                    "subscription_id": sub.id,
                    "container_id": containers.get(number) if number else sub.container_id,
                    "container_number": number,
                    "provider": sub.provider,
                    "provider_event_id": key,
                    "event_type": e.event_type.value,
                    "event_code": e.event_code,
                    "classifier": e.classifier.value,
                    "event_at": e.event_at,
                    "location_unlocode": locode,
                    "location_name": (e.location_name or "")[:200] or None,
                    "location_role": resolve_role(
                        e.location_role, locode, pol=shipment.pol, pod=shipment.pod
                    ).value,
                    "vessel_name": (e.vessel_name or "")[:120] or None,
                    "vessel_imo": e.vessel_imo if e.vessel_imo and len(e.vessel_imo) == 7 else None,
                    "voyage_no": (e.voyage_no or "")[:32] or None,
                    "empty_indicator": e.empty_indicator.value if e.empty_indicator else None,
                    "source_event": (e.source_event or "")[:120] or None,
                    "raw": e.raw,
                    "received_at": now,
                }
            )
        return rows

    def _position_rows(
        self, sub: TrackingSubscription, shipment: Shipment, snapshot: TrackingSnapshot
    ) -> builtins.list[dict[str, Any]]:
        rows: list[dict[str, Any]] = []
        seen: set[tuple[str, datetime]] = set()
        for p in snapshot.positions:
            vessel_key = (p.vessel_imo or (p.vessel_name or "").upper())[:120]
            if not vessel_key or (vessel_key, p.position_at) in seen:
                continue
            seen.add((vessel_key, p.position_at))
            rows.append(
                {
                    "id": new_id(),
                    "tenant_id": self._ctx.tenant_id,
                    "shipment_id": shipment.id,
                    "provider": sub.provider,
                    "vessel_key": vessel_key,
                    "vessel_name": (p.vessel_name or "")[:120] or None,
                    "vessel_imo": p.vessel_imo if p.vessel_imo and len(p.vessel_imo) == 7 else None,
                    "latitude": p.latitude.quantize(_MICRO),
                    "longitude": p.longitude.quantize(_MICRO),
                    "speed_knots": p.speed_knots.quantize(_CENTI)
                    if p.speed_knots is not None
                    else None,
                    "heading_degrees": p.heading_degrees,
                    "position_at": p.position_at,
                }
            )
        return rows

    @staticmethod
    def _view(shipment: Shipment, booking: Booking | None) -> ShipmentView:
        live = (
            booking if booking is not None and booking.status not in DEAD_BOOKING_STATUSES else None
        )
        return ShipmentView(
            pol=shipment.pol,
            pod=shipment.pod,
            etd=shipment.etd,
            eta=shipment.eta,
            booked_vessel_name=live.vessel_name if live else None,
            booked_vessel_imo=live.vessel_imo if live else None,
            booked_voyage_no=live.voyage_no if live else None,
        )

    @staticmethod
    def _free_days(booking: Booking | None) -> int | None:
        if booking is None or booking.status in DEAD_BOOKING_STATUSES:
            return None
        return booking.free_days_destination

    # --- #259 origin detention and per-diem cost (ADR 0355)

    async def _selected_quote(self, shipment_id: uuid.UUID) -> FreightQuote | None:
        """The freight quote chosen for the shipment (selected, or with a booking request)."""
        repo = FreightQuoteRepository(self._s.shipments.db)
        chosen: list[FreightQuote] = []
        for status in (FreightQuoteStatus.SELECTED, FreightQuoteStatus.BOOKING_REQUESTED):
            rows, _ = await repo.search(
                QuoteFilters(shipment_id=shipment_id, status=status.value), cursor=None, limit=50
            )
            chosen.extend(rows)
        return max(chosen, key=lambda q: (q.updated_at, q.id), default=None)

    @staticmethod
    def _free_days_origin(booking: Booking | None, quote: FreightQuote | None) -> int | None:
        if (
            booking is not None
            and booking.status not in DEAD_BOOKING_STATUSES
            and booking.free_days_origin is not None
        ):
            return booking.free_days_origin
        return quote.free_days_origin if quote is not None else None

    @staticmethod
    def _per_diem(quote: FreightQuote | None) -> Amount | None:
        if quote is None or quote.per_diem_amount is None or quote.per_diem_currency is None:
            return None
        return Amount(quote.per_diem_amount, quote.per_diem_currency)

    async def _apply_milestones(
        self, shipment: Shipment, tracked: Sequence[TrackedEvent], *, now: datetime
    ) -> int:
        existing = {m.code: m for m in await self._s.milestones.for_shipment(shipment.id)}
        applied = 0
        for update in milestones_from(tracked):
            current = existing.get(update.code.value)
            if update.actual_at is not None:
                if update.actual_at > now + FUTURE_TOLERANCE:
                    continue
                # A person's actual time is never overwritten by tracking.
                if (
                    current is not None
                    and current.actual_at is not None
                    and current.source != MilestoneSource.CARRIER_API.value
                ):
                    continue
                if current is not None and current.actual_at == update.actual_at:
                    continue
                record = MilestoneRecord(
                    code=update.code,
                    actual_at=update.actual_at,
                    location=_valid_locode(update.location),
                    source=MilestoneSource.CARRIER_API,
                )
            else:
                if current is not None and (
                    current.actual_at is not None or current.planned_at == update.planned_at
                ):
                    continue
                record = MilestoneRecord(
                    code=update.code,
                    planned_at=update.planned_at,
                    location=_valid_locode(update.location),
                    source=MilestoneSource.CARRIER_API,
                )
            result = await self._coordinator.apply(shipment.id, MilestoneRecorded(milestone=record))
            applied += int(result.changed)
        return applied

    async def _apply_schedule(self, shipment: Shipment, tracked: Sequence[TrackedEvent]) -> None:
        schedule = schedule_from(tracked)
        booking = await self._s.bookings.current_for(shipment.id)
        changes: dict[str, Any] = {}
        if schedule.etd is not None and schedule.etd != shipment.etd:
            changes["etd"] = schedule.etd
        if schedule.eta is not None and schedule.eta != shipment.eta:
            changes["eta"] = schedule.eta
        if booking is not None and booking.status not in DEAD_BOOKING_STATUSES:
            if schedule.vessel_name and schedule.vessel_name != booking.vessel_name:
                changes["vessel_name"] = schedule.vessel_name[:120]
            if schedule.voyage_no and schedule.voyage_no != booking.voyage_no:
                changes["voyage_no"] = schedule.voyage_no[:32]
        etd = changes.get("etd", shipment.etd)
        eta = changes.get("eta", shipment.eta)
        if etd is not None and eta is not None and eta < etd:
            # Inconsistent provider data: keep the departure, drop the arrival estimate.
            changes.pop("eta", None)
            if shipment.eta is not None and shipment.eta < etd:
                changes.pop("etd", None)
        if not changes:
            return
        try:
            await self._coordinator.apply(shipment.id, ScheduleUpdated(**changes))
        except BadRequestError as exc:
            log.info("tracking_schedule_skipped", shipment_id=str(shipment.id), reason=exc.message)

    async def _track_moves(
        self, shipment: Shipment, before: TrackSnapshot, report: IngestReport
    ) -> builtins.list[Alert]:
        """The coordinator derived the tracks from the milestones just recorded (ADR 0071); note
        what moved, and raise an alert when the cargo sailed but the export clearance the
        operations track needs to reach Sailed isn't recorded."""
        after = snapshot_of(shipment)
        for track in PARALLEL_TRACKS:
            if after.state(track) != before.state(track):
                report.transitions.append(f"{track.value}:{after.state(track)}")
        done = {
            m.code
            for m in await self._s.milestones.for_shipment(shipment.id)
            if m.actual_at is not None
        }
        if (
            MilestoneCode.SAILED.value in done
            and shipment.trade_direction == TradeDirection.EXPORT.value
            and not at_least(Track.OPS, after.ops, OpsState.SAILED)
        ):
            return [Alert(TrackingAlertKind.SAILED_BEFORE_CLEARANCE, "sailed_before_clearance")]
        return []

    # ================================================================ alerts

    def _alert_text(self, shipment: Shipment, alert: Alert) -> tuple[str, str | None]:
        d = alert.data
        values = {
            "ref": shipment.ref,
            "location": d.get("location") or shipment.pod or shipment.pol or "?",
            "vessel": d.get("new_vessel") or d.get("vessel_name") or "?",
            "booked": d.get("booked_vessel") or "?",
            "hours": d.get("hours", ""),
            "days": d.get("days", ""),
            "to": str(d.get("to", ""))[:16].replace("T", " "),
            "from_": str(d.get("from", ""))[:16].replace("T", " "),
            "since": str(d.get("since", ""))[:16].replace("T", " "),
            "container": d.get("container_number") or "-",
            "at": str(d.get("expires_at", ""))[:16].replace("T", " "),
        }
        titles, details = copy.TRACKING_ALERTS, copy.TRACKING_ALERT_DETAILS
        if d.get("free_time_kind") == FreeTimeKind.ORIGIN_DETENTION.value:  # --- #259
            titles = {**titles, **copy.TRACKING_ALERTS_ORIGIN}
            details = {**details, **copy.TRACKING_ALERT_DETAILS_ORIGIN}
        title = titles[alert.kind.value].format(**values)
        detail_tpl = details.get(alert.kind.value)
        return title[:300], detail_tpl.format(**values) if detail_tpl else None

    async def _raise(self, shipment: Shipment, alert: Alert, *, now: datetime) -> bool:
        """Record the alert (domain event, and a task when someone must act). Idempotent: an
        alert whose task already exists is not raised again. Returns whether it was raised."""
        key = f"tracking:{shipment.id}:{alert.dedupe_key}"[:200]
        title, detail = self._alert_text(shipment, alert)
        if alert.kind in TASK_ALERTS:
            if await self._s.tasks.get_by_dedupe_key(key) is not None:
                return False
            await self._add_task(shipment, title, detail, key, due_at=None)
        await self._r.activity.append(
            self._ctx,
            type="tracking.alert",
            subject_type=SUBJECT,
            subject_id=shipment.id,
            payload={
                "ref": shipment.ref,
                "kind": alert.kind.value,
                "title": title,
                "data": _json(alert.data),
            },
        )
        return True

    async def _add_task(
        self,
        shipment: Shipment,
        title: str,
        detail: str | None,
        key: str,
        *,
        due_at: datetime | None,
    ) -> None:
        base = {
            "title": title,
            "detail": detail,
            "due_at": due_at,
            "subject_type": "shipment",
            "subject_id": shipment.id,
        }
        try:
            await self._coordinator.apply(
                shipment.id,
                TaskAdded(
                    task=TaskCreate.model_validate(
                        {**base, "assignee_user_id": shipment.owner_user_id}
                    ),
                    source=TaskSource.TRACKING,
                    dedupe_key=key,
                ),
            )
        except BadRequestError:
            # The owner left the workspace: leave the task unassigned rather than lose it.
            await self._coordinator.apply(
                shipment.id,
                TaskAdded(
                    task=TaskCreate.model_validate(base), source=TaskSource.TRACKING, dedupe_key=key
                ),
            )

    async def _draft_buyer_update(self, shipment: Shipment, alert: Alert) -> bool:
        """Draft a buyer update for approval (never sent without one unless a policy allows)."""
        if self._approvals is None:
            return False
        party = await self._s.parties.get_live(shipment.customer_id)
        if party is None:
            return False
        contact = next(
            (c for c in await self._contacts(party.id) if c.email),
            None,
        )
        if contact is None:
            log.info("buyer_update_no_contact", shipment_id=str(shipment.id))
            return False
        d = alert.data
        updates = copy.BUYER_UPDATES
        body_line = updates[alert.kind.value].format(
            ref=shipment.ref,
            location=d.get("location") or shipment.pod or shipment.pol or "",
            vessel=d.get("new_vessel") or d.get("vessel_name") or updates["unknown"],
            eta=_date_text(shipment.eta),
            previous=_date_text(_parse_dt(d.get("from"))),
        )
        body = "\n\n".join(
            [updates["greeting"].format(name=contact.name), body_line, updates["closing"]]
        )
        subject = updates["subject"].format(
            ref=shipment.ref, headline=updates[f"headline_{alert.kind.value}"]
        )
        alert_title, _ = self._alert_text(shipment, alert)
        try:
            await self._approvals.propose(
                ProposalCreate(
                    automation=AutomationKey.LIVE_TRACKING,
                    action_type=ActionType.SEND_BUYER_UPDATE,
                    summary=subject[:300],
                    subject_type=SUBJECT,
                    subject_id=shipment.id,
                    channel=Channel.EMAIL,
                    recipient_party_id=party.id,
                    recipient_contact_ids=[contact.id],
                    payload={"subject": subject[:300], "body": body},
                    reasoning={
                        "trigger": copy.TRACKING_REASONING["trigger"].format(alert=alert_title),
                        "reasoning": copy.TRACKING_REASONING["reasoning"],
                        "if_approved": copy.TRACKING_REASONING["if_approved"].format(
                            name=contact.name
                        ),
                    },
                    dedupe_key=f"tracking:{shipment.id}:{alert.dedupe_key}"[:200],
                    # Carrier data triggered it; the words are our buyer-update template.
                    trigger_provenance=Provenance.EXTERNAL_SYSTEM,
                    content_provenance=ContentProvenance.TEMPLATE,
                )
            )
        except (AppError, ValidationError) as exc:
            log.info(
                "buyer_update_not_drafted", shipment_id=str(shipment.id), reason=str(exc)[:200]
            )
            return False
        return True

    async def _contacts(self, party_id: uuid.UUID) -> builtins.list[Contact]:
        contacts = await self._r.contacts.for_party(party_id)
        return sorted(contacts, key=lambda c: (not c.is_primary, c.created_at))

    # ================================================================ free time

    async def plan_free_time(self, shipment: Shipment, *, now: datetime) -> builtins.list[str]:
        """Make the pending free-time timers match the current clocks (ADR 0056)."""
        existing = [
            t
            for t in await self._s.timers.pending_for_subject(SUBJECT, shipment.id)
            if t.kind == TrackingTimerKind.FREE_TIME.value
        ]
        if shipment.status in TERMINAL_STATUSES:
            for t in existing:
                t.status = TimerStatus.CANCELLED.value
            return []
        plan = await self.free_time_plan(shipment, now=now)
        wanted = {p.dedupe_key for p in plan}
        for t in existing:
            if t.dedupe_key not in wanted:
                t.status = TimerStatus.CANCELLED.value
        for p in plan:
            payload: dict[str, Any] = {
                "shipment_id": str(shipment.id),
                "kind": p.clock.kind.value,
                "container_number": p.clock.container_number,
                "expires_at": p.clock.expires_at.isoformat(),
                "hours_before": p.hours_before,
            }
            timer = await self._s.timers.schedule(
                tenant_id=self._ctx.tenant_id,
                kind=TrackingTimerKind.FREE_TIME.value,
                subject_type=SUBJECT,
                subject_id=shipment.id,
                due_at=p.due_at,
                payload=payload,
                dedupe_key=p.dedupe_key,
            )
            if timer.status == TimerStatus.CANCELLED.value:
                timer.status = TimerStatus.PENDING.value
                timer.due_at = p.due_at
                timer.payload = payload
        await self._s.timers.flush()
        return sorted(wanted)

    async def free_time_plan(
        self, shipment: Shipment, *, now: datetime, include_past: bool = False
    ) -> builtins.list[PlannedFreeTimeAlert]:
        rows = await self._r.events.for_shipment(shipment.id)
        subs = await self._r.subscriptions.for_shipment(shipment.id)
        booking = await self._s.bookings.current_for(shipment.id)
        quote = await self._selected_quote(shipment.id)
        clocks = free_time_clocks(
            [to_tracked(r) for r in rows],
            free_days_destination=self._free_days(booking),
            provider_last_free_days=_lfds(subs),
            free_days_origin=self._free_days_origin(booking, quote),
        )
        return list(plan_free_time_alerts(shipment.id, clocks, now=now, include_past=include_past))

    async def free_time_due(self, shipment_id: uuid.UUID, *, dedupe_key: str) -> bool:
        """A free-time timer fired: raise its alert unless the plan moved on (stale timer)."""
        shipment = await self._s.shipments.get_live(shipment_id)
        if shipment is None or shipment.status in TERMINAL_STATUSES:
            return False
        now = clock.now()
        plan = await self.free_time_plan(shipment, now=now, include_past=True)
        current = next((p for p in plan if p.dedupe_key == dedupe_key), None)
        if current is None:
            return False
        if current.hours_before > 0 and now >= current.clock.expires_at:
            # An early warning delivered after the free time already ended: the expiry alert says it.
            return False
        kind = (
            TrackingAlertKind.FREE_DAYS_EXPIRED
            if current.hours_before == 0
            else TrackingAlertKind.FREE_DAYS_EXPIRING
        )
        alert = Alert(
            kind,
            dedupe_key.removeprefix(f"shipment:{shipment.id}:"),
            {
                "hours": current.hours_before,
                "container_number": current.clock.container_number,
                "expires_at": current.clock.expires_at.isoformat(),
                "free_time_kind": current.clock.kind.value,
            },
        )
        return await self._raise(shipment, alert, now=now)

    # ================================================================ helpers

    def _default_provider(self) -> str:
        name = self._providers.default_name if self._providers is not None else None
        if name is None:
            raise BadRequestError(copy.TRACKING["not_configured"])
        return name

    async def _shipment(self, shipment_id: uuid.UUID) -> Shipment:
        shipment = await self._s.shipments.get_live(shipment_id)
        if shipment is None:
            raise NotFoundError(
                copy.SHIPMENT["not_found"], context={"shipment_id": str(shipment_id)}
            )
        return shipment

    @staticmethod
    def _event_read(row: TrackingEvent) -> TrackingEventRead:
        return TrackingEventRead(
            id=row.id,
            event_type=row.event_type,
            event_code=row.event_code,
            label=copy.TRACKING_EVENT_LABELS.get(row.event_code, row.event_code),
            classifier=row.classifier,
            event_at=row.event_at,
            location_unlocode=row.location_unlocode,
            location_name=row.location_name,
            location_role=row.location_role,
            vessel_name=row.vessel_name,
            vessel_imo=row.vessel_imo,
            voyage_no=row.voyage_no,
            container_number=row.container_number,
            container_id=row.container_id,
            provider=row.provider,
            source_event=row.source_event,
            received_at=row.received_at,
        )

    async def _record(self, row: TrackingSubscription, action: AuditAction, event: str) -> None:
        await self._r.audit.record(
            self._ctx,
            action=action,
            subject_type=SUBSCRIPTION_SUBJECT,
            subject_id=row.id,
            summary=f"{event}: {row.ref_type} {row.ref_value} ({row.provider})",
        )
        await self._r.activity.append(
            self._ctx,
            type=event,
            subject_type=SUBJECT,
            subject_id=row.shipment_id,
            payload={
                "subscription_id": str(row.id),
                "ref_type": row.ref_type,
                "ref_value": row.ref_value,
                "provider": row.provider,
                "status": row.status,
            },
        )


_MICRO = Decimal("0.000001")
_CENTI = Decimal("0.01")


def _parse_dt(value: object) -> datetime | None:
    if not isinstance(value, str):
        return None
    try:
        return datetime.fromisoformat(value)
    except ValueError:
        return None


def _json(data: dict[str, Any]) -> dict[str, JsonValue]:
    return {
        k: v if isinstance(v, str | int | float | bool) or v is None else str(v)
        for k, v in data.items()
    }

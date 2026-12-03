"""Operations screen summary (ADR 0042): one read-only call for the dashboard.

- decisions waiting: pending approvals not yet expired;
- overnight activity: events done by automations since 18:00 yesterday in the tenant's time zone,
  counted per automation;
- at-risk shipments (blocking first), next hard cut-offs with countdown targets;
- required documents of active shipments (statuses live from the documents, ADR 0041) and open
  mismatches;
- receivables: open and overdue invoices per currency and ageing bucket from the payments module
  (amounts only for finance, ADR 0044, 0063);
- "AI at work": the latest automation events with display lines from `app.core.copy`.
"""

from __future__ import annotations

import uuid
from datetime import datetime, time, timedelta
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from app.core import clock, copy
from app.core.approval_constants import AutomationKey
from app.core.rules_constants import RequirementKind
from app.core.shipment_constants import (
    ACTIVE_PHASES,
    CUTOFF_DONE_MILESTONE,
    PHASE_ORDER,
    CutoffKind,
    RequiredDocStatus,
    RiskLevel,
)
from app.core.tenancy import TenantContext
from app.repositories.identity import TenantRepository
from app.repositories.operations import OperationsRepository
from app.schemas.activity import EventRead
from app.schemas.operations import (
    AtRisk,
    AtRiskShipment,
    AutomationActivity,
    CutoffClock,
    DecisionsWaiting,
    DocumentsSummary,
    OperationsSummary,
    OvernightActivity,
    PhaseCount,
    ReceivablesSummary,
)
from app.schemas.shipment import tracks_of
from app.services.receivables_service import ReceivablesService
from app.services.shipments.requirements import live_status

OVERNIGHT_FROM = time(18, 0)
CUTOFF_HORIZON = timedelta(days=14)
_READY = {RequiredDocStatus.APPROVED, RequiredDocStatus.WAIVED}
_IN_REVIEW = {RequiredDocStatus.RECEIVED, RequiredDocStatus.IN_REVIEW}


def overnight_since(now: datetime, timezone: str) -> datetime:
    """18:00 yesterday in the tenant's zone (UTC result)."""
    try:
        zone = ZoneInfo(timezone)
    except (ZoneInfoNotFoundError, ValueError):
        zone = ZoneInfo("UTC")
    local = now.astimezone(zone)
    start = datetime.combine(local.date() - timedelta(days=1), OVERNIGHT_FROM, tzinfo=zone)
    return start.astimezone(now.tzinfo)


class OperationsService:
    def __init__(
        self,
        ctx: TenantContext,
        repo: OperationsRepository,
        tenants: TenantRepository,
        *,
        receivables: ReceivablesService | None = None,
    ) -> None:
        self._ctx = ctx
        self._r = repo
        self._tenants = tenants
        self._receivables = receivables

    async def summary(
        self, *, since: datetime | None = None, limit: int = 10, feed_limit: int = 20
    ) -> OperationsSummary:
        now = clock.now()
        tenant = await self._tenants.get(self._ctx.tenant_id)
        since = since or overnight_since(now, tenant.timezone if tenant else "UTC")
        count, oldest = await self._r.pending_decisions(now=now)
        active = await self._r.active_shipment_ids()
        return OperationsSummary(
            generated_at=now,
            decisions=DecisionsWaiting(count=count, oldest_at=oldest),
            overnight=await self._overnight(since),
            at_risk=await self._at_risk(limit),
            phases=await self._phases(),
            next_cutoffs=await self._cutoffs(now, limit),
            documents=await self._documents(active),
            receivables=await self._receivables_summary(),
            ai_feed=[
                EventRead.model_validate(e)
                for e in await self._r.latest_automation_events(limit=feed_limit)
            ],
        )

    async def _receivables_summary(self) -> ReceivablesSummary:
        if self._receivables is None:
            return ReceivablesSummary(
                available=False, message=copy.OPERATIONS["receivables_pending"]
            )
        p = await self._receivables.summary()
        count = sum(a.count for a in p.money_in_motion)
        overdue = sum(a.count for a in p.overdue)
        if count == 0:
            message = copy.OPERATIONS["receivables_none"]
        elif overdue == 0:
            message = copy.OPERATIONS["receivables_clear"].format(count=count)
        else:
            message = copy.OPERATIONS["receivables_overdue"].format(overdue=overdue, count=count)
        return ReceivablesSummary(
            available=True,
            message=message,
            amounts_visible=p.amounts_visible,
            outstanding=p.money_in_motion,
            overdue=p.overdue,
            ageing=p.ageing,
            overdue_invoices=overdue,
            reminders_waiting=p.reminders_waiting,
            realisation_open=p.realisation_open,
        )

    async def _overnight(self, since: datetime) -> OvernightActivity:
        counts: dict[AutomationKey, int] = {}
        total = 0
        for event_type, automation, n in await self._r.automation_event_counts(since=since):
            total += n
            key = automation or copy.EVENT_AUTOMATIONS.get(event_type)
            if key is None or key not in AutomationKey.__members__.values():
                continue
            counts[AutomationKey(key)] = counts.get(AutomationKey(key), 0) + n
        return OvernightActivity(
            since=since,
            total=total,
            by_automation=[
                AutomationActivity(
                    automation=key, name=copy.AUTOMATION_NAMES[key.value], count=counts[key]
                )
                for key in sorted(counts, key=lambda k: (-counts[k], k.value))
            ],
        )

    async def _at_risk(self, limit: int) -> AtRisk:
        count, rows = await self._r.at_risk(limit=limit)
        return AtRisk(
            count=count,
            shipments=[
                AtRiskShipment.model_validate(
                    {
                        "id": s.id,
                        "ref": s.ref,
                        "phase": s.phase,
                        "tracks": tracks_of(s)["tracks"],
                        "risk_level": RiskLevel(s.risk_level),
                        "risk_label": copy.RISK_LABELS[s.risk_level],
                        "reason": str(s.risk_reasons[0].get("message")) if s.risk_reasons else None,
                        "etd": s.etd,
                    }
                )
                for s in rows
            ],
        )

    async def _phases(self) -> list[PhaseCount]:
        counts = await self._r.phase_counts()
        return [
            PhaseCount(phase=ph, label=copy.PHASE_LABELS[ph.value], count=counts.get(ph.value, 0))
            for ph in PHASE_ORDER
            if ph in ACTIVE_PHASES
        ]

    async def _cutoffs(self, now: datetime, limit: int) -> list[CutoffClock]:
        pairs = await self._r.upcoming_cutoffs(now=now, until=now + CUTOFF_HORIZON)
        done = await self._r.done_milestones([s.id for s, _ in pairs])
        clocks: list[CutoffClock] = []
        for shipment, booking in pairs:
            for kind in CutoffKind:
                at: datetime | None = getattr(booking, f"{kind.value}_cutoff")
                if at is None or at < now or CUTOFF_DONE_MILESTONE[kind] in done[shipment.id]:
                    continue
                clocks.append(
                    CutoffClock(
                        shipment_id=shipment.id,
                        ref=shipment.ref,
                        kind=kind,
                        label=copy.CUTOFF_LABELS[kind.value],
                        at=at,
                        seconds_left=int((at - now).total_seconds()),
                    )
                )
        clocks.sort(key=lambda c: (c.at, c.ref, c.kind.value))
        return clocks[:limit]

    async def _documents(self, ids: list[uuid.UUID]) -> DocumentsSummary:
        rows = await self._r.requirements(ids)
        documents = await self._r.current_documents(ids)
        ready = in_review = awaited = 0
        for row in rows:
            if row.requirement_kind != RequirementKind.DOCUMENT:
                continue  # --- #128: no documents (ADR 0285); they hold through blocks_stage
            status, _ = live_status(row, documents.get(row.shipment_id, []))
            if status in _READY:
                ready += 1
            elif status in _IN_REVIEW:
                in_review += 1
            else:
                awaited += 1
        return DocumentsSummary(
            ready=ready,
            in_review=in_review,
            awaited=awaited,
            mismatches=await self._r.open_mismatches(ids),
        )

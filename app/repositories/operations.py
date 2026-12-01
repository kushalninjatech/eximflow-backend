"""Read-only aggregates for the Operations screen (ADR 0042). Tenant-scoped through RLS."""

from __future__ import annotations

import builtins
import uuid
from collections.abc import Sequence
from datetime import datetime

from sqlalchemy import case, func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.approval_constants import ApprovalStatus
from app.core.constants import ActorType
from app.core.rules_constants import DiscrepancyStatus
from app.core.shipment_constants import ACTIVE_STATUSES, RiskLevel
from app.models.approval import Approval
from app.models.audit import DomainEvent
from app.models.check import Discrepancy
from app.models.document import Document
from app.models.shipment import Booking, Milestone, Shipment
from app.models.shipment_requirement import ShipmentDocRequirement
from app.repositories.shipment import CUTOFF_COLUMNS
from app.repositories.shipment_requirement import DocumentFact

_ACTIVE = Shipment.status.in_([s.value for s in ACTIVE_STATUSES])


class OperationsRepository:
    def __init__(self, db: AsyncSession) -> None:
        self.db = db

    async def pending_decisions(self, *, now: datetime) -> tuple[int, datetime | None]:
        stmt = select(func.count(Approval.id), func.min(Approval.created_at)).where(
            Approval.status == ApprovalStatus.PENDING.value,
            or_(Approval.expires_at.is_(None), Approval.expires_at > now),
        )
        count, oldest = (await self.db.execute(stmt)).one()
        return int(count), oldest

    async def automation_event_counts(
        self, *, since: datetime
    ) -> builtins.list[tuple[str, str | None, int]]:
        """(type, payload automation, count) of events not done by a person since `since`."""
        automation = DomainEvent.payload["automation"].astext
        stmt = (
            select(DomainEvent.type, automation, func.count())
            .where(
                DomainEvent.created_at >= since,
                DomainEvent.actor_type != ActorType.HUMAN.value,
            )
            .group_by(DomainEvent.type, automation)
        )
        return [(t, a, int(n)) for t, a, n in (await self.db.execute(stmt)).all()]

    async def latest_automation_events(self, *, limit: int) -> builtins.list[DomainEvent]:
        stmt = (
            select(DomainEvent)
            .where(DomainEvent.actor_type != ActorType.HUMAN.value)
            .order_by(DomainEvent.created_at.desc(), DomainEvent.id.desc())
            .limit(limit)
        )
        return list((await self.db.execute(stmt)).scalars())

    async def at_risk(self, *, limit: int) -> tuple[int, builtins.list[Shipment]]:
        risky = [RiskLevel.BLOCKING.value, RiskLevel.WATCH.value]
        base = select(Shipment).where(
            Shipment.archived_at.is_(None), _ACTIVE, Shipment.risk_level.in_(risky)
        )
        count = (
            await self.db.execute(select(func.count()).select_from(base.subquery()))
        ).scalar_one()
        severity = case((Shipment.risk_level == RiskLevel.BLOCKING.value, 0), else_=1)
        stmt = base.order_by(severity, Shipment.etd.asc().nulls_last(), Shipment.id).limit(limit)
        return int(count), list((await self.db.execute(stmt)).scalars())

    async def phase_counts(self) -> dict[str, int]:
        """Active shipments per board phase (ADR 0071)."""
        stmt = (
            select(Shipment.phase, func.count(Shipment.id))
            .where(Shipment.archived_at.is_(None), _ACTIVE)
            .group_by(Shipment.phase)
        )
        return {str(k): int(n) for k, n in (await self.db.execute(stmt)).all()}

    async def active_shipment_ids(self) -> builtins.list[uuid.UUID]:
        stmt = select(Shipment.id).where(Shipment.archived_at.is_(None), _ACTIVE)
        return list((await self.db.execute(stmt)).scalars())

    async def upcoming_cutoffs(
        self, *, now: datetime, until: datetime
    ) -> builtins.list[tuple[Shipment, Booking]]:
        """Current bookings of active shipments with any cut-off in [now, until)."""
        window = or_(
            *[(getattr(Booking, c) >= now) & (getattr(Booking, c) < until) for c in CUTOFF_COLUMNS]
        )
        stmt = (
            select(Shipment, Booking)
            .join(Booking, Booking.shipment_id == Shipment.id)
            .where(Shipment.archived_at.is_(None), _ACTIVE, Booking.is_current.is_(True), window)
        )
        return [(s, b) for s, b in (await self.db.execute(stmt)).all()]

    async def done_milestones(self, shipment_ids: Sequence[uuid.UUID]) -> dict[uuid.UUID, set[str]]:
        out: dict[uuid.UUID, set[str]] = {sid: set() for sid in shipment_ids}
        if not shipment_ids:
            return out
        stmt = select(Milestone.shipment_id, Milestone.code).where(
            Milestone.shipment_id.in_(list(shipment_ids)), Milestone.actual_at.is_not(None)
        )
        for sid, code in (await self.db.execute(stmt)).all():
            out[sid].add(code)
        return out

    async def requirements(
        self, shipment_ids: Sequence[uuid.UUID]
    ) -> builtins.list[ShipmentDocRequirement]:
        if not shipment_ids:
            return []
        stmt = select(ShipmentDocRequirement).where(
            ShipmentDocRequirement.shipment_id.in_(list(shipment_ids)),
            ShipmentDocRequirement.is_required.is_(True),
        )
        return list((await self.db.execute(stmt)).scalars())

    async def current_documents(
        self, shipment_ids: Sequence[uuid.UUID]
    ) -> dict[uuid.UUID, builtins.list[DocumentFact]]:
        out: dict[uuid.UUID, builtins.list[DocumentFact]] = {sid: [] for sid in shipment_ids}
        if not shipment_ids:
            return out
        stmt = select(
            Document.shipment_id,
            Document.id,
            Document.document_type_code,
            Document.status,
            Document.created_at,
        ).where(Document.shipment_id.in_(list(shipment_ids)), Document.is_current.is_(True))
        for sid, doc_id, code, status, created_at in (await self.db.execute(stmt)).all():
            if sid is not None:
                out[sid].append(DocumentFact(doc_id, code, status, created_at))
        return out

    async def open_mismatches(self, shipment_ids: Sequence[uuid.UUID]) -> int:
        if not shipment_ids:
            return 0
        stmt = select(func.count(Discrepancy.id)).where(
            Discrepancy.shipment_id.in_(list(shipment_ids)),
            Discrepancy.status == DiscrepancyStatus.OPEN.value,
        )
        return int((await self.db.execute(stmt)).scalar_one())

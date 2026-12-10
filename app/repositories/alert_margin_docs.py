"""Read-only queries for the quotation-margin and documents-incomplete alert sources (#669).

Kept apart from `app.repositories.alerts` so sibling alert tickets append without conflicts. Every
entity-scoped table gets its member scope explicitly (ADR 0130)."""

from __future__ import annotations

import builtins
import uuid
from dataclasses import dataclass
from datetime import date, datetime
from decimal import Decimal
from typing import Any

from sqlalchemy import Date, cast, func, select
from sqlalchemy.dialects.postgresql import aggregate_order_by
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.sql.elements import ColumnElement

from app.core.alert_constants import MAX_PER_SOURCE
from app.core.rules_constants import RequirementLevel, RequirementStage
from app.core.sales_constants import MarginApprovalStatus
from app.core.shipment_constants import ACTIVE_STATUSES
from app.db.entities import entity_scope
from app.models.orders import Quotation
from app.models.party import Party
from app.models.shipment import Booking, Shipment
from app.models.shipment_requirement import ShipmentDocRequirement
from app.repositories.reports.sources import _PENDING_DOCS

# Documents that must be ready before the cargo leaves.
PRE_DEPARTURE_STAGES = (
    RequirementStage.PLANNING.value,
    RequirementStage.BOOKING.value,
    RequirementStage.DOCS.value,
    RequirementStage.CUSTOMS.value,
)


@dataclass(frozen=True)
class LowMarginQuotationRow:
    id: uuid.UUID
    ref: str
    revision: int
    status: str
    customer: str
    valid_until: date | None
    margin_pct: Decimal | None
    approved_pct: Decimal
    approved_by: uuid.UUID | None
    currency: str
    total_amount: Decimal | None


@dataclass(frozen=True)
class IncompleteDocsRow:
    shipment_id: uuid.UUID
    ref: str
    departs_on: date
    count: int
    names: builtins.list[str]


class SalesDocsAlertQueries:
    def __init__(self, db: AsyncSession) -> None:
        self.db = db

    def _in_scope(self, *models: Any) -> builtins.list[ColumnElement[bool]]:
        scope = entity_scope(self.db.sync_session)
        if scope is None:
            return []
        allowed = sorted(scope)
        return [m.entity_id.in_(allowed) for m in models]

    async def approved_low_margin_quotations(
        self, since: datetime
    ) -> builtins.list[LowMarginQuotationRow]:
        q = Quotation
        stmt = (
            select(
                q.id,
                q.ref,
                q.revision,
                q.status,
                Party.legal_name,
                q.valid_until,
                q.margin_pct,
                q.margin_approval_pct,
                q.margin_approval_by,
                q.currency,
                q.total_amount,
            )
            .join(Party, Party.id == q.customer_id)
            .where(
                q.margin_approval_status == MarginApprovalStatus.APPROVED.value,
                q.status.in_(["draft", "sent", "accepted"]),
                q.margin_approval_at.is_not(None),
                q.margin_approval_at >= since,
                *self._in_scope(q),
            )
            .order_by(q.margin_approval_at.desc(), q.id)
            .limit(MAX_PER_SOURCE)
        )
        return [
            LowMarginQuotationRow(r[0], r[1], r[2], r[3], r[4], r[5], r[6], r[7], r[8], r[9], r[10])
            for r in (await self.db.execute(stmt)).all()
            if r[7] is not None
        ]

    async def shipments_with_pending_documents(
        self, *, time_zone: str, until: date
    ) -> builtins.list[IncompleteDocsRow]:
        """Active shipments leaving on or before `until` (the tenant's date) with required,
        mandatory pre-departure documents not ready; one row per shipment."""
        r, s = ShipmentDocRequirement, Shipment
        b = Booking
        cutoff = func.coalesce(b.doc_cutoff, b.si_cutoff)
        departs = func.least(cutoff, func.coalesce(b.etd, s.etd))
        departs_on = cast(func.timezone(time_zone, departs), Date)
        stmt = (
            select(
                s.id,
                s.ref,
                departs_on.label("departs_on"),
                func.count(r.id),
                func.array_agg(aggregate_order_by(r.name, r.name.asc(), r.id.asc())),
            )
            .select_from(r)
            .join(s, s.id == r.shipment_id)
            .outerjoin(b, (b.shipment_id == s.id) & b.is_current.is_(True))
            .where(
                r.is_required.is_(True),
                r.level == RequirementLevel.MANDATORY.value,
                r.status.in_(_PENDING_DOCS),
                r.needed_by_stage.in_(PRE_DEPARTURE_STAGES),
                s.archived_at.is_(None),
                s.status.in_([v.value for v in ACTIVE_STATUSES]),
                departs.is_not(None),
                departs_on <= until,
                *self._in_scope(s),
            )
            .group_by(s.id, s.ref, departs_on)
            .order_by(departs_on, s.id)
            .limit(MAX_PER_SOURCE)
        )
        return [
            IncompleteDocsRow(r_[0], r_[1], r_[2], int(r_[3]), list(r_[4]))
            for r_ in (await self.db.execute(stmt)).all()
        ]

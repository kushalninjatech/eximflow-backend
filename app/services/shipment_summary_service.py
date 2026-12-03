"""The shipment at a glance (SHP-03 header, SHP-03a plan): the four tracks, documents progress,
money, regulatory obligations and the next deadlines across tracks (ADR 0090). Read only: statuses
are computed live from the facts, nothing is written. Money amounts and invoice dates are shown
only to people who may see money (finance:read, as on the party summary, ADR 0078)."""

from __future__ import annotations

import uuid
from collections import Counter
from datetime import UTC, date, datetime, time

from app.core import clock, copy
from app.core.exceptions import NotFoundError
from app.core.execution_constants import (
    DeadlineKind,
    PackingListStatus,
    TransportDocumentStatus,
)
from app.core.rules_constants import RequirementKind
from app.core.shipment_constants import (
    MilestoneCode,
    OpsState,
    RequiredDocStatus,
    RiskLevel,
    ShipmentPhase,
    ShipmentStatus,
    Track,
)
from app.core.shipment_status import at_least
from app.repositories.shipment import ShipmentRepositories
from app.repositories.shipment_summary import ShipmentSummaryRepository
from app.schemas.shipment import RiskReasonRead, tracks_of
from app.schemas.shipment_execution import (
    DeadlineRead,
    DocumentsSummary,
    MoneyAmount,
    MoneySummary,
    RegulatorySummary,
    ShipmentSummary,
)
from app.services.shipments.coordinator import ShipmentCoordinator
from app.services.shipments.requirements import is_open, live_status

# How many upcoming deadlines the header shows.
DEADLINES = 10


def _end_of(day: date) -> datetime:
    """A due date is met until the end of that day (UTC)."""
    return datetime.combine(day, time(23, 59, 59), tzinfo=UTC)


class ShipmentSummaryService:
    def __init__(
        self,
        repos: ShipmentRepositories,
        coordinator: ShipmentCoordinator,
        figures: ShipmentSummaryRepository,
        *,
        money_visible: bool,
    ) -> None:
        self._r = repos
        self._coordinator = coordinator
        self._figures = figures
        self._money_visible = money_visible

    async def summary(self, shipment_id: uuid.UUID) -> ShipmentSummary:
        s = await self._r.shipments.get_live(shipment_id)
        if s is None:
            raise NotFoundError(copy.SHIPMENT["not_found"])
        now = clock.now()
        facts = await self._coordinator.track_facts(s)
        booking = await self._r.bookings.current_for(s.id)
        names = await self._r.shipments.party_names([s.customer_id])
        ports = await self._r.shipments.ports([p for p in (s.pol, s.pod) if p])
        deadlines: list[DeadlineRead] = []

        # ---- documents
        rows = await self._r.requirements.for_shipment(s.id, only_required=True)
        documents = await self._coordinator.requirements.documents(s.id)
        statuses = Counter[RequiredDocStatus]()
        overdue = 0
        for row in rows:
            status, _ = live_status(row, documents)
            # --- #128: references, registrations and statements are no documents (ADR 0285);
            # an open one with a due date is still a deadline.
            is_document = row.requirement_kind == RequirementKind.DOCUMENT
            if is_document:
                statuses[status] += 1
            if row.due_at is not None and is_open(row, status):
                overdue += int(is_document and row.due_at < now)
                deadlines.append(
                    DeadlineRead(
                        kind=DeadlineKind.DOCUMENT_DUE,
                        track=Track.DOCUMENTS,
                        at=row.due_at,
                        label=copy.DEADLINE_LABELS["document_due"].format(name=row.name),
                        ref=row.document_type_code,
                        overdue=row.due_at < now,
                    )
                )
        done = statuses[RequiredDocStatus.APPROVED] + statuses[RequiredDocStatus.WAIVED]
        required = statuses.total()  # --- #128: the document rows only
        transport = await self._r.transport_documents.for_shipment(s.id)
        latest = transport[-1] if transport else None
        pl = await self._r.packing_lists.for_shipment(s.id)
        containers = await self._r.containers.for_shipment(s.id)
        vgm = await self._r.vgm.current_for_containers([c.id for c in containers])
        documents_summary = DocumentsSummary(
            required=required,
            approved=statuses[RequiredDocStatus.APPROVED],
            waived=statuses[RequiredDocStatus.WAIVED],
            in_review=statuses[RequiredDocStatus.IN_REVIEW],
            received=statuses[RequiredDocStatus.RECEIVED],
            missing=statuses[RequiredDocStatus.MISSING],
            percent_complete=(done * 100) // required if required else 0,
            outstanding_mandatory=list(facts.documents_outstanding),
            overdue=overdue,
            transport_document_id=latest.id if latest else None,
            transport_document_status=TransportDocumentStatus(latest.status) if latest else None,
            transport_document_number=latest.number if latest else None,
            packing_list_status=PackingListStatus(pl.status) if pl else None,
            containers=len(containers),
            containers_with_vgm=len(vgm),
        )

        # ---- operations: cut-offs, sailing, arrival
        ops = OpsState(s.ops_state)
        for cutoff in ShipmentCoordinator.cutoffs_of(booking, facts.milestones_done):
            if cutoff.done or at_least(Track.OPS, ops, OpsState.SAILED):
                continue
            deadlines.append(
                DeadlineRead(
                    kind=DeadlineKind.CUTOFF,
                    track=Track.OPS,
                    at=cutoff.at,
                    label=copy.CUTOFF_LABELS[cutoff.kind.value],
                    ref=cutoff.kind.value,
                    overdue=cutoff.at < now,
                )
            )
        if s.etd is not None and not at_least(Track.OPS, ops, OpsState.SAILED):
            deadlines.append(_dated(DeadlineKind.SAILING, Track.OPS, s.etd, now))
        if s.eta is not None and not at_least(Track.OPS, ops, OpsState.ARRIVED):
            deadlines.append(_dated(DeadlineKind.ARRIVAL, Track.OPS, s.eta, now))

        # ---- money
        totals = await self._figures.invoice_totals(s.id)
        today = now.date()
        invoices_due = await self._figures.open_invoices_due(s.id)
        if self._money_visible:
            for item in invoices_due:
                deadlines.append(
                    DeadlineRead(
                        kind=DeadlineKind.INVOICE_DUE,
                        track=Track.MONEY,
                        at=_end_of(item.due),
                        label=copy.DEADLINE_LABELS["invoice_due"].format(ref=item.ref or ""),
                        ref=item.ref,
                        overdue=item.due < today,
                    )
                )
        cargo = (
            [MoneyAmount(currency=s.value_currency, amount=s.value_amount)]
            if s.value_amount is not None and s.value_currency is not None
            else []
        )
        money = MoneySummary(
            visible=self._money_visible,
            cargo_value=cargo if self._money_visible else [],
            invoices=sum(t.count for t in totals),
            invoiced=[MoneyAmount(currency=t.currency, amount=t.total) for t in totals]
            if self._money_visible
            else [],
            settled=[MoneyAmount(currency=t.currency, amount=t.settled) for t in totals]
            if self._money_visible
            else [],
            outstanding=[MoneyAmount(currency=t.currency, amount=t.outstanding) for t in totals]
            if self._money_visible
            else [],
            overdue_invoices=sum(1 for i in invoices_due if i.due < today),
            payment_overdue=s.payment_overdue,
        )

        # ---- regulatory
        for item in await self._figures.realisations_due(s.id):
            deadlines.append(
                DeadlineRead(
                    kind=DeadlineKind.REALISATION_DUE,
                    track=Track.REGULATORY,
                    at=_end_of(item.due),
                    label=copy.DEADLINE_LABELS["realisation_due"],
                    ref=item.ref,
                    overdue=item.due < today,
                )
            )
        clearance = (
            MilestoneCode.CUSTOMS_CLEARED
            if s.trade_direction == "export"
            else (MilestoneCode.IMPORT_CLEARED)
        )
        regulatory = RegulatorySummary(
            outstanding_for_customs=list(facts.pre_shipment_outstanding),
            clearance_recorded=clearance in facts.milestones_done,
            realisation_required=s.realisation_required,
            realisations=facts.realisations,
            realisations_complete=facts.realisations_complete,
            incentive_claims_open=facts.incentive_claims_open,
        )

        # ---- tasks
        open_tasks = await self._r.tasks.for_shipment(s.id, open_only=True)
        for task in open_tasks:
            if task.due_at is not None:
                deadlines.append(
                    DeadlineRead(
                        kind=DeadlineKind.TASK_DUE,
                        track=Track.SHIPMENT,
                        at=task.due_at,
                        label=copy.DEADLINE_LABELS["task_due"].format(title=task.title),
                        ref=str(task.id),
                        overdue=task.due_at < now,
                    )
                )
        deadlines.sort(key=lambda d: (d.at, d.kind.value))
        return ShipmentSummary(
            shipment_id=s.id,
            ref=s.ref,
            status=ShipmentStatus(s.status),
            phase=ShipmentPhase(s.phase),
            phase_label=copy.PHASE_LABELS[s.phase],
            tracks=tracks_of(s)["tracks"],
            risk_level=RiskLevel(s.risk_level),
            risk_reasons=[RiskReasonRead.model_validate(r) for r in s.risk_reasons],
            customer_id=s.customer_id,
            customer_name=names.get(s.customer_id),
            pol=s.pol,
            pod=s.pod,
            pol_name=ports[s.pol].name if s.pol and s.pol in ports else None,
            pod_name=ports[s.pod].name if s.pod and s.pod in ports else None,
            vessel_name=booking.vessel_name if booking else None,
            voyage_no=booking.voyage_no if booking else None,
            booking_number=booking.booking_number if booking else None,
            rollovers=await self._r.rollovers.count_for_shipment(s.id),
            etd=s.etd,
            eta=s.eta,
            documents=documents_summary,
            money=money,
            regulatory=regulatory,
            next_deadlines=deadlines[:DEADLINES],
            open_tasks=len(open_tasks),
            overdue_tasks=await self._r.tasks.count_overdue(s.id, now=now),
            version=s.version,
        )


def _dated(kind: DeadlineKind, track: Track, at: datetime, now: datetime) -> DeadlineRead:
    return DeadlineRead(
        kind=kind,
        track=track,
        at=at,
        label=copy.DEADLINE_LABELS[kind.value],
        overdue=at < now,
    )

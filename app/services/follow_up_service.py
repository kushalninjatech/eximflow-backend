"""Follow-ups ("Follow-ups", BUILD_PROMPT §8.7; ADR 0054): open chases and their next step.

Triggers open (or find) one follow-up per awaited thing and run the FollowUpGraph:

- a carrier cut-off reminder (T-48/24/6 h, ADR 0022) chases the booking's forwarder or carrier;
- a required document that hasn't arrived (rule-pack engine, never a model) chases its provider;
- a commitment found by intake (`open_commitment`, called by the inbox module) chases the party
  that made it, from its due date.

People see the open chases with their next step, and can snooze or stop them.
"""

from __future__ import annotations

import uuid
from collections.abc import Sequence
from dataclasses import dataclass, field
from datetime import datetime, time, timedelta

from pydantic import ValidationError

from app.core import clock, copy
from app.core.compose_constants import (
    OPEN_FOLLOW_UP_STATUSES,
    EscalationStep,
    FollowUpKind,
    FollowUpStatus,
    FollowUpTimer,
)
from app.core.config import get_settings
from app.core.constants import AuditAction, PartyRole
from app.core.exceptions import BadRequestError, ConflictError, NotFoundError
from app.core.http import ensure_version
from app.core.ids import new_id
from app.core.rules_constants import STAGE_ORDER as REQUIREMENT_STAGES
from app.core.rules_constants import Provider, RequirementLevel
from app.core.shipment_constants import TERMINAL_STATUSES, CutoffKind
from app.core.shipment_status import checkpoint, snapshot_of
from app.core.tenancy import TenantContext
from app.models.follow_up import FollowUp
from app.models.shipment import Shipment
from app.repositories.follow_up import FollowUpRepositories
from app.rules.requirements import RequiredDocument, ShipmentFacts
from app.schemas.follow_up import (
    FollowUpPage,
    FollowUpRead,
    FollowUpStepRead,
    SnoozeRequest,
    StopRequest,
)
from app.services.approval_service import ApprovalService
from app.services.followups.graph import SUBJECT, FollowUpGraph, FollowUpSettings, FollowUpState
from app.services.followups.memory import MemoryFactsSource, NoMemoryFacts
from app.services.rule_pack_service import RulePackService

CUTOFF_ITEMS: dict[CutoffKind, str] = {
    CutoffKind.SI: "SI",
    CutoffKind.VGM: "VGM",
    CutoffKind.DG: "DG declaration",
    CutoffKind.CY: "gate-in",
    CutoffKind.DOCUMENTS: "documents",
}
# Who provides a document -> which master-data party we chase (None: the owner is told).
CHASED_PROVIDERS = frozenset(
    {Provider.SUPPLIER, Provider.FORWARDER, Provider.CARRIER, Provider.BUYER}
)
MISSING_SCAN_INTERVAL = timedelta(hours=24)


@dataclass(frozen=True)
class FollowUpServiceSettings:
    graph: FollowUpSettings = field(default_factory=FollowUpSettings)
    snooze_max: timedelta = timedelta(days=30)

    @classmethod
    def from_config(cls) -> FollowUpServiceSettings:
        s = get_settings()
        return cls(
            graph=FollowUpSettings(
                step_interval=timedelta(hours=s.follow_up_step_interval_h),
                quiet_start=time(s.outbox_quiet_hours_start, 0),
                quiet_end=time(s.outbox_quiet_hours_end, 0),
            ),
            snooze_max=timedelta(days=s.follow_up_snooze_max_days),
        )


class FollowUpService:
    def __init__(
        self,
        ctx: TenantContext,
        repos: FollowUpRepositories,
        approvals: ApprovalService,
        *,
        memory: MemoryFactsSource | None = None,
        settings: FollowUpServiceSettings | None = None,
    ) -> None:
        self._ctx = ctx
        self._r = repos
        self._settings = settings or FollowUpServiceSettings()
        self._graph = FollowUpGraph(
            ctx, repos, approvals, memory or NoMemoryFacts(), self._settings.graph
        )

    # ================================================================ reads (API)

    async def search(
        self,
        *,
        statuses: Sequence[FollowUpStatus] = tuple(OPEN_FOLLOW_UP_STATUSES),
        shipment_id: uuid.UUID | None = None,
        kind: FollowUpKind | None = None,
        cursor: str | None = None,
        limit: int | None = None,
    ) -> FollowUpPage:
        rows, next_cursor = await self._r.follow_ups.search(
            statuses=[s.value for s in statuses],
            shipment_id=shipment_id,
            kind=kind.value if kind else None,
            cursor=cursor,
            limit=limit,
        )
        names = await self._r.shipments.shipments.party_names(
            [r.party_id for r in rows if r.party_id]
        )
        return FollowUpPage(
            items=[await self._read(r, names, with_steps=False) for r in rows],
            next_cursor=next_cursor,
        )

    async def get(self, follow_up_id: uuid.UUID) -> FollowUpRead:
        row = await self._require(follow_up_id)
        names = await self._r.shipments.shipments.party_names(
            [row.party_id] if row.party_id else []
        )
        return await self._read(row, names, with_steps=True)

    # ================================================================ snooze / stop (API)

    async def snooze(
        self, follow_up_id: uuid.UUID, data: SnoozeRequest, *, expected_version: int | None
    ) -> FollowUpRead:
        row = await self._require(follow_up_id, lock=True)
        if expected_version is not None:
            ensure_version(expected_version, row.version)
        self._ensure_open(row)
        now = clock.now()
        until = data.until if data.until is not None else now + timedelta(hours=data.hours or 0)
        if until <= now + timedelta(minutes=59) or until > now + self._settings.snooze_max:
            raise BadRequestError(
                copy.FOLLOW_UPS["snooze_range"].format(days=self._settings.snooze_max.days)
            )
        previous = row.status
        row.status = FollowUpStatus.SNOOZED.value
        row.snoozed_until = until
        row.next_due_at = until
        row.version += 1
        row.updated_by = self._ctx.actor_id
        await self._r.timers.cancel_for_subject(SUBJECT, row.id)
        await self._r.timers.schedule(
            tenant_id=self._ctx.tenant_id,
            kind=FollowUpTimer.STEP.value,
            subject_type=SUBJECT,
            subject_id=row.id,
            due_at=until,
            dedupe_key=f"follow_up:{row.id}:snooze:{int(until.timestamp())}",
        )
        await self._r.follow_ups.flush()
        await self._log(
            row,
            AuditAction.UPDATE,
            "follow_up.snoozed",
            copy.FOLLOW_UPS["snoozed"].format(until=until.isoformat(), title=row.title),
            {"status": {"from": previous, "to": row.status}},
        )
        return await self.get(row.id)

    async def stop(
        self, follow_up_id: uuid.UUID, data: StopRequest, *, expected_version: int | None
    ) -> FollowUpRead:
        row = await self._require(follow_up_id, lock=True)
        if expected_version is not None:
            ensure_version(expected_version, row.version)
        self._ensure_open(row)
        previous = row.status
        row.status = FollowUpStatus.STOPPED.value
        row.stop_reason = data.reason
        row.next_step = None
        row.next_due_at = None
        row.snoozed_until = None
        row.version += 1
        row.updated_by = self._ctx.actor_id
        await self._r.timers.cancel_for_subject(SUBJECT, row.id)
        await self._r.follow_ups.flush()
        await self._log(
            row,
            AuditAction.UPDATE,
            "follow_up.stopped",
            copy.FOLLOW_UPS["stopped"].format(title=row.title),
            {"status": {"from": previous, "to": row.status}},
        )
        return await self.get(row.id)

    # ================================================================ triggers

    async def on_cutoff_reminder(
        self,
        shipment_id: uuid.UUID,
        *,
        booking_id: uuid.UUID,
        cutoff: CutoffKind,
        cutoff_at: datetime,
    ) -> FollowUpState | None:
        """A T-48/24/6 h cut-off reminder fired: chase the booking's forwarder (or carrier)."""
        shipment = await self._r.shipments.shipments.get_live(shipment_id)
        booking = await self._r.shipments.bookings.current_for(shipment_id)
        if shipment is None or booking is None or booking.id != booking_id:
            return None
        if getattr(booking, f"{cutoff.value}_cutoff") != cutoff_at:
            return None  # the cut-off moved; the coordinator planned new reminders for it
        party_id = booking.forwarder_id or booking.carrier_id
        item = CUTOFF_ITEMS[cutoff]
        row = await self._open(
            kind=FollowUpKind.CUTOFF,
            dedupe_key=f"follow_up:cutoff:{shipment_id}:{cutoff.value}:{int(cutoff_at.timestamp())}",
            title=copy.FOLLOW_UPS["cutoff_title"].format(
                cutoff=copy.CUTOFF_LABELS[cutoff.value], ref=shipment.ref
            ),
            item=item,
            shipment=shipment,
            party_id=party_id,
            due_at=cutoff_at,
            subject_type="cutoff",
            subject_id=booking.id,
        )
        return await self._graph.run(row.id, now=clock.now())

    async def scan_missing_documents(self, shipment_id: uuid.UUID) -> list[FollowUpState]:
        """Chase required documents (rule-pack engine) that third parties haven't provided."""
        now = clock.now()
        # Close chases whose item arrived (a document uploaded, a cut-off done) since their last
        # step: nothing else would wake them.
        for open_row in await self._r.follow_ups.open_for_shipment(shipment_id):
            locked = await self._r.follow_ups.get_locked(open_row.id)
            if locked is not None and not await self._graph.still_needed(locked, now):
                await self._graph.resolve(locked, now=now)
        shipment = await self._r.shipments.shipments.get_live(shipment_id)
        if shipment is None or shipment.status in TERMINAL_STATUSES:
            return []
        facts = await self._facts(shipment)
        if facts is None:
            return []
        preview = await self._rule_packs().preview(facts)
        present = {
            d.document_type_code for d in await self._r.lookups.current_documents(shipment_id)
        }
        # Chase what is due by the next required-documents checkpoint (ADR 0071: from the tracks).
        reached = checkpoint(snapshot_of(shipment))
        horizon = min(REQUIREMENT_STAGES.index(reached) + 1, len(REQUIREMENT_STAGES) - 1)
        states: list[FollowUpState] = []
        for doc in preview.documents:
            if not self._chaseable(doc, present, horizon):
                continue
            party_id = await self._provider_party(shipment, doc.provider)
            row = await self._open(
                kind=FollowUpKind.MISSING_DOCUMENT,
                dedupe_key=f"follow_up:missing:{shipment_id}:{doc.document_type_code}",
                title=copy.FOLLOW_UPS["missing_title"].format(document=doc.name, ref=shipment.ref),
                item=doc.name,
                shipment=shipment,
                party_id=party_id,
                due_at=None,
                subject_type="document_type",
                subject_id=None,
            )
            if row.steps_taken == 0 and row.status == FollowUpStatus.OPEN:
                states.append(await self._graph.run(row.id, now=clock.now()))
        await self.schedule_next_scan(shipment_id)
        return states

    async def schedule_next_scan(self, shipment_id: uuid.UUID) -> None:
        """Keep looking once a day while the shipment is active (also in shadow mode, where the
        scan itself is a dry run: ADR 0212)."""
        next_scan = clock.now() + MISSING_SCAN_INTERVAL
        await self._r.timers.schedule(
            tenant_id=self._ctx.tenant_id,
            kind=FollowUpTimer.MISSING_DOCUMENTS.value,
            subject_type="shipment",
            subject_id=shipment_id,
            due_at=next_scan,
            dedupe_key=f"follow_up:scan:{shipment_id}:{next_scan:%Y%m%d}",
        )

    async def open_commitment(
        self,
        *,
        key: str,
        item: str,
        party_id: uuid.UUID,
        due_at: datetime,
        shipment_id: uuid.UUID | None = None,
        commitment_id: uuid.UUID | None = None,
        ref: str | None = None,
        start_now: bool = False,
    ) -> FollowUp:
        """For intake: a party promised `item` by `due_at`. The party comes from master data
        (the thread's linked party), never from message text; so does `item` (a fixed label).

        `commitment_id` links the Smart inbox commitment: the chase ends once intake sees the
        promise kept (ADR 0063). `start_now` runs the first step at once (the promised time has
        already passed) instead of scheduling it for `due_at`."""
        shipment = await self._r.shipments.shipments.get_live(shipment_id) if shipment_id else None
        row = await self._open(
            kind=FollowUpKind.COMMITMENT,
            dedupe_key=f"follow_up:commitment:{key}"[:200],
            title=copy.FOLLOW_UPS["commitment_title"].format(
                item=item, ref=shipment.ref if shipment else (ref or item)
            ),
            item=item[:120],
            shipment=shipment,
            party_id=party_id,
            due_at=due_at,
            subject_type="commitment",
            subject_id=commitment_id,
        )
        if row.steps_taken == 0:
            if start_now:
                await self._graph.run(row.id, now=clock.now())
                return row
            row.next_due_at = due_at
            await self._r.timers.schedule(
                tenant_id=self._ctx.tenant_id,
                kind=FollowUpTimer.COMMITMENT_DUE.value,
                subject_type=SUBJECT,
                subject_id=row.id,
                due_at=due_at,
                dedupe_key=f"follow_up:{row.id}:commitment:{int(due_at.timestamp())}",
            )
            await self._r.follow_ups.flush()
        return row

    async def resolve_commitment(self, commitment_id: uuid.UUID) -> bool:
        """Intake saw the promise kept: end its chase now (idempotent). True if one ended."""
        row = await self._r.follow_ups.by_dedupe_key(
            f"follow_up:commitment:{commitment_id}"[:200], lock=True
        )
        if row is None or row.status not in OPEN_FOLLOW_UP_STATUSES:
            return False
        await self._graph.resolve(row, now=clock.now())
        return True

    async def run_step(self, follow_up_id: uuid.UUID) -> FollowUpState:
        """A step timer (or a commitment's due date) fired."""
        return await self._graph.run(follow_up_id, now=clock.now())

    # ================================================================ helpers

    async def _open(
        self,
        *,
        kind: FollowUpKind,
        dedupe_key: str,
        title: str,
        item: str,
        shipment: Shipment | None,
        party_id: uuid.UUID | None,
        due_at: datetime | None,
        subject_type: str | None,
        subject_id: uuid.UUID | None,
    ) -> FollowUp:
        existing = await self._r.follow_ups.by_dedupe_key(dedupe_key, lock=True)
        if existing is not None:
            return existing
        row = await self._r.follow_ups.insert_if_absent(
            FollowUp(
                id=new_id(),
                tenant_id=self._ctx.tenant_id,
                kind=kind.value,
                dedupe_key=dedupe_key,
                title=title[:300],
                item=item[:120],
                shipment_id=shipment.id if shipment else None,
                subject_type=subject_type,
                subject_id=subject_id,
                party_id=party_id,
                owner_user_id=shipment.owner_user_id if shipment else None,
                due_at=due_at,
                status=FollowUpStatus.OPEN.value,
                steps_taken=0,
                next_step=EscalationStep.REMINDER.value,
                version=1,
                created_by=self._ctx.actor_id,
                updated_by=self._ctx.actor_id,
            )
        )
        await self._log(
            row,
            AuditAction.CREATE,
            "follow_up.opened",
            copy.FOLLOW_UPS["opened"].format(title=title),
        )
        return row

    @staticmethod
    def _chaseable(doc: RequiredDocument, present: set[str], horizon: int) -> bool:
        if doc.document_type_code in present or doc.level is not RequirementLevel.MANDATORY:
            return False
        if doc.provider is Provider.US:
            return False
        needed = REQUIREMENT_STAGES.index(doc.needed_by_stage)
        return needed <= horizon

    async def _provider_party(self, shipment: Shipment, provider: Provider) -> uuid.UUID | None:
        if provider not in CHASED_PROVIDERS:
            return None
        if provider is Provider.BUYER:
            return shipment.customer_id
        booking = await self._r.shipments.bookings.current_for(shipment.id)
        if provider is Provider.FORWARDER:
            return booking.forwarder_id if booking else None
        if provider is Provider.CARRIER:
            return (booking.carrier_id or booking.forwarder_id) if booking else None
        # Supplier: the drop-shipping supplier, else the first supplier on the order's POs.
        if shipment.shipper_id is not None:
            shipper = await self._r.shipments.parties.get_live(shipment.shipper_id)
            if shipper is not None and PartyRole.SUPPLIER.value in shipper.roles:
                return shipper.id
        if shipment.sales_order_id is not None:
            suppliers = await self._r.lookups.supplier_ids_for_sales_order(shipment.sales_order_id)
            return suppliers[0] if suppliers else None
        return None

    async def _facts(self, shipment: Shipment) -> ShipmentFacts | None:
        lines = await self._r.shipments.lines.for_shipment(shipment.id)
        tenant = await self._r.tenants.get(self._ctx.tenant_id)
        categories: set[str] = set()
        for line in lines:
            if line.product_id:
                product = await self._r.shipments.products.get_live(line.product_id)
                if product is not None:
                    categories.add(product.category)
        try:
            return ShipmentFacts.model_validate(
                {
                    "trade_direction": shipment.trade_direction,
                    "origin_country": shipment.origin_country or (tenant.country if tenant else ""),
                    "destination_country": shipment.destination_country,
                    "transport_mode": shipment.mode,
                    "incoterm": shipment.incoterm,
                    "payment_method": shipment.payment_method,
                    "lc_present": True if shipment.lc_id else None,
                    "on_date": shipment.etd.date() if shipment.etd else None,
                    "hs_codes": sorted({line.hs_code for line in lines if line.hs_code}),
                    "product_categories": sorted(categories),
                    "packing_materials": [shipment.packing_material]
                    if shipment.packing_material
                    else [],
                }
            )
        except ValidationError:
            return None

    def _rule_packs(self) -> RulePackService:
        r = self._r
        return RulePackService(
            self._ctx,
            r.rule_packs,
            r.rule_pack_versions,
            r.rules,
            r.dependencies,
            r.suggestions,
            r.audit,
            r.events,
        )

    async def _require(self, follow_up_id: uuid.UUID, *, lock: bool = False) -> FollowUp:
        row = (
            await self._r.follow_ups.get_locked(follow_up_id)
            if lock
            else await self._r.follow_ups.get(follow_up_id)
        )
        if row is None:
            raise NotFoundError(copy.FOLLOW_UPS["not_found"])
        return row

    @staticmethod
    def _ensure_open(row: FollowUp) -> None:
        if row.status not in OPEN_FOLLOW_UP_STATUSES:
            raise ConflictError(
                copy.FOLLOW_UPS["not_open"].format(
                    status=copy.FOLLOW_UP_STATUS_LABELS[row.status].lower()
                ),
                details={"status": row.status},
            )

    async def _log(
        self,
        row: FollowUp,
        action: AuditAction,
        event: str,
        line: str,
        changes: dict[str, object] | None = None,
    ) -> None:
        await self._r.audit.record(
            self._ctx,
            action=action,
            subject_type=SUBJECT,
            subject_id=row.id,
            summary=line[:500],
            changes=changes,
        )
        await self._r.events.append(
            self._ctx,
            type=event,
            subject_type=SUBJECT,
            subject_id=row.id,
            payload={
                "kind": row.kind,
                "status": row.status,
                "shipment_id": str(row.shipment_id) if row.shipment_id else None,
                "line": line,
            },
        )

    async def _read(
        self, row: FollowUp, names: dict[uuid.UUID, str], *, with_steps: bool
    ) -> FollowUpRead:
        steps = await self._r.steps.for_follow_up(row.id) if with_steps else []
        return FollowUpRead(
            id=row.id,
            kind=FollowUpKind(row.kind),
            title=row.title,
            item=row.item,
            status=FollowUpStatus(row.status),
            status_label=copy.FOLLOW_UP_STATUS_LABELS[row.status],
            shipment_id=row.shipment_id,
            subject_type=row.subject_type,
            subject_id=row.subject_id,
            party_id=row.party_id,
            party_name=names.get(row.party_id) if row.party_id else None,
            owner_user_id=row.owner_user_id,
            due_at=row.due_at,
            steps_taken=row.steps_taken,
            next_step=EscalationStep(row.next_step) if row.next_step else None,
            next_step_label=copy.FOLLOW_UP_STEP_LABELS[row.next_step] if row.next_step else None,
            next_due_at=row.next_due_at,
            snoozed_until=row.snoozed_until,
            last_approval_id=row.last_approval_id,
            stop_reason=row.stop_reason,
            resolved_at=row.resolved_at,
            version=row.version,
            created_at=row.created_at,
            steps=[FollowUpStepRead.model_validate(s, from_attributes=True) for s in steps],
        )

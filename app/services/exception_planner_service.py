"""ExceptionPlanner (BUILD_PROMPT §8.12, ADR 0057): when a shipment's plan breaks, propose 2-3
recovery options with their consequences and the messages each needs; a person picks one and it
becomes tasks (through `ShipmentCoordinator`), follow-up timers and drafts (through
`ApprovalService.propose`).

Options and their numbers are computed deterministically (`tracking.recovery`). Only the message
wording comes from a model, and a person reviews every message in Approvals before it is sent.
"""

from __future__ import annotations

import builtins
import uuid
from datetime import datetime, timedelta
from decimal import Decimal
from typing import Any

from pydantic import ValidationError

from app.core import clock, copy
from app.core.approval_constants import AutomationKey
from app.core.constants import AuditAction, Channel
from app.core.exceptions import AppError, BadRequestError, ConflictError, NotFoundError
from app.core.http import ensure_version
from app.core.logging import get_logger
from app.core.shipment_constants import TERMINAL_STATUSES, TaskSource
from app.core.tenancy import TenantContext
from app.core.tracking_constants import (
    ExceptionKind,
    ExceptionStatus,
    FreightQuoteStatus,
    MessageRecipientRole,
    RecoveryOptionKey,
    TrackingTimerKind,
)
from app.models.shipment import Booking, Shipment
from app.models.tracking import ShipmentException
from app.repositories.freight import QuoteFilters
from app.repositories.tracking_unit import TrackingUnit
from app.schemas.approval import ProposalCreate
from app.schemas.shipment import TaskCreate
from app.schemas.tracking import (
    ExceptionChoose,
    ExceptionPlanRequest,
    MoneyOut,
    RecoveryMessageRead,
    RecoveryOptionRead,
    RecoveryTaskRead,
    ShipmentExceptionListRead,
    ShipmentExceptionPage,
    ShipmentExceptionRead,
)
from app.services.approval_service import ApprovalService
from app.services.freight.landed_cost import compare_quotes
from app.services.freight_quote_service import quote_facts
from app.services.recovery_wording import (
    RecoveryWriter,
    Slot,
    TemplateRecoveryWriter,
    WordingRequest,
)
from app.services.shipments.coordinator import DEAD_BOOKING_STATUSES, ShipmentCoordinator
from app.services.shipments.proposals import TaskAdded
from app.services.tracking.analysis import Alert, ShipmentView
from app.services.tracking.recovery import (
    AlternativeQuote,
    ExceptionFacts,
    Money,
    RecoveryOption,
    plan_options,
)

log = get_logger("exceptions")

SUBJECT = "shipment_exception"
SHIPMENT_SUBJECT = "shipment"
QUOTE_STATUSES = (FreightQuoteStatus.RECEIVED.value, FreightQuoteStatus.SELECTED.value)
CURRENT_QUOTE_STATUSES = (
    FreightQuoteStatus.SELECTED.value,
    FreightQuoteStatus.BOOKING_REQUESTED.value,
)


def _iso(value: datetime | None) -> str | None:
    return value.isoformat() if value is not None else None


def _date(value: datetime | None) -> str:
    return value.strftime("%d %b %Y") if value is not None else copy.BUYER_UPDATES["unknown"]


def _parse(value: object) -> datetime | None:
    if not isinstance(value, str):
        return None
    try:
        return datetime.fromisoformat(value)
    except ValueError:
        return None


def to_read(row: ShipmentException) -> ShipmentExceptionRead:
    options = []
    for o in row.options:
        cost = o.get("cost")
        options.append(
            RecoveryOptionRead(
                key=o["key"],
                title=o["title"],
                detail=o["detail"],
                delay_days=o.get("delay_days"),
                cost=MoneyOut(amount=Decimal(cost["amount"]), currency=cost["currency"])
                if cost
                else None,
                cost_note=o["cost_note"],
                buyer_impact=o["buyer_impact"],
                buyer_impact_label=copy.BUYER_IMPACT_LABELS[o["buyer_impact"]],
                new_eta=_parse(o.get("new_eta")),
                messages=[RecoveryMessageRead.model_validate(m) for m in o.get("messages", [])],
                tasks=[RecoveryTaskRead.model_validate(t) for t in o.get("tasks", [])],
                follow_up_hours=list(o.get("follow_up_hours", [])),
                quote_id=o.get("quote_id"),
            )
        )
    return ShipmentExceptionRead(
        id=row.id,
        shipment_id=row.shipment_id,
        kind=ExceptionKind(row.kind),
        status=ExceptionStatus(row.status),
        summary=row.summary,
        facts=row.facts,
        options=options,
        wording="ai" if row.wording_ai_run_id is not None else "template",
        chosen_option=RecoveryOptionKey(row.chosen_option) if row.chosen_option else None,
        chosen_by=row.chosen_by,
        chosen_at=row.chosen_at,
        outcome=row.outcome,
        note=row.note,
        created_at=row.created_at,
        version=row.version,
    )


class ExceptionPlannerService:
    def __init__(
        self,
        ctx: TenantContext,
        unit: TrackingUnit,
        *,
        approvals: ApprovalService,
        writer: RecoveryWriter,
    ) -> None:
        self._ctx = ctx
        self._u = unit
        self._approvals = approvals
        self._writer = writer
        self._coordinator = ShipmentCoordinator(ctx, unit.shipments)

    # ================================================================ read

    async def list(self, shipment_id: uuid.UUID) -> builtins.list[ShipmentExceptionRead]:
        await self._shipment(shipment_id)
        return [to_read(r) for r in await self._u.tracking.exceptions.for_shipment(shipment_id)]

    async def list_all(
        self,
        *,
        status: ExceptionStatus | None = None,
        shipment_id: uuid.UUID | None = None,
        cursor: str | None = None,
        limit: int | None = None,
    ) -> ShipmentExceptionPage:
        """Every exception of the workspace, newest first. Plain records: no AI is involved."""
        rows, next_cursor, refs = await self._u.tracking.exceptions.page_all(
            status=status.value if status else None,
            shipment_id=shipment_id,
            cursor=cursor,
            limit=limit,
        )
        items = [
            ShipmentExceptionListRead(**to_read(r).model_dump(), shipment_ref=refs[r.shipment_id])
            for r in rows
        ]
        return ShipmentExceptionPage(items=items, next_cursor=next_cursor)

    async def get(self, shipment_id: uuid.UUID, exception_id: uuid.UUID) -> ShipmentExceptionRead:
        return to_read(await self._exception(shipment_id, exception_id))

    # ================================================================ plan

    async def plan(
        self, shipment_id: uuid.UUID, request: ExceptionPlanRequest
    ) -> ShipmentExceptionRead:
        shipment = await self._shipment(shipment_id)
        if shipment.status in TERMINAL_STATUSES:
            raise ConflictError(copy.SHIPMENT["closed"], details={"code": "shipment_closed"})
        booking = await self._booking(shipment)
        facts = await self._facts(request.kind, shipment, booking, view=None, alert=None)
        options = plan_options(facts)
        stored, run_id = await self._render(shipment, facts, options, use_writer=True)
        existing = next(
            (
                e
                for e in await self._u.tracking.exceptions.for_shipment(shipment.id)
                if e.kind == request.kind.value and e.status == ExceptionStatus.OPEN.value
            ),
            None,
        )
        summary = self._summary(facts, shipment)
        if existing is not None:
            existing.facts = self._facts_json(facts)
            existing.options = stored
            existing.summary = summary
            existing.wording_ai_run_id = run_id
            existing.note = request.note or existing.note
            existing.version += 1
            existing.updated_by = self._ctx.actor_id
            await self._u.tracking.exceptions.flush()
            row = existing
        else:
            row = await self._u.tracking.exceptions.add(
                ShipmentException(
                    tenant_id=self._ctx.tenant_id,
                    shipment_id=shipment.id,
                    kind=request.kind.value,
                    status=ExceptionStatus.OPEN.value,
                    summary=summary,
                    facts=self._facts_json(facts),
                    options=stored,
                    wording_ai_run_id=run_id,
                    note=request.note,
                    outcome={},
                    created_by=self._ctx.actor_id,
                    updated_by=self._ctx.actor_id,
                )
            )
        await self._record(row, AuditAction.CREATE, "shipment.exception_planned")
        await self._u.tracking.exceptions.refresh(row)
        return to_read(row)

    async def open_for_alert(self, shipment: Shipment, alert: Alert, view: ShipmentView) -> None:
        """Tracking found a rolled container: open a plan with template wording (no model call
        inside the ingest transaction); a person can re-plan for AI wording."""
        key = f"exception:{shipment.id}:{alert.dedupe_key}"[:200]
        if await self._u.tracking.exceptions.by_dedupe_key(key) is not None:
            return
        booking = await self._booking(shipment)
        facts = await self._facts(
            ExceptionKind.ROLLED_CONTAINER, shipment, booking, view=view, alert=alert
        )
        options = plan_options(facts)
        stored, _ = await self._render(shipment, facts, options, use_writer=False)
        row = await self._u.tracking.exceptions.add(
            ShipmentException(
                tenant_id=self._ctx.tenant_id,
                shipment_id=shipment.id,
                kind=ExceptionKind.ROLLED_CONTAINER.value,
                status=ExceptionStatus.OPEN.value,
                summary=self._summary(facts, shipment, alert),
                facts=self._facts_json(facts, alert),
                options=stored,
                outcome={},
                dedupe_key=key,
            )
        )
        await self._record(row, AuditAction.CREATE, "shipment.exception_opened")

    async def _facts(
        self,
        kind: ExceptionKind,
        shipment: Shipment,
        booking: Booking | None,
        *,
        view: ShipmentView | None,
        alert: Alert | None,
    ) -> ExceptionFacts:
        planned_etd = view.etd if view is not None else (booking.etd if booking else shipment.etd)
        planned_eta = shipment.baseline_eta or (view.eta if view is not None else shipment.eta)
        next_sailing: datetime | None = None
        if alert is not None:
            at = _parse(alert.data.get("event_at"))
            if at is not None and planned_etd is not None and at > planned_etd:
                next_sailing = at
        elif shipment.etd is not None and planned_etd is not None and shipment.etd > planned_etd:
            next_sailing = shipment.etd
        transit = None
        if booking is not None and booking.etd is not None and booking.eta is not None:
            transit = max(0, (booking.eta - booking.etd).days)
        booked = (booking.forwarder_id or booking.carrier_id) if booking else None
        return ExceptionFacts(
            kind=kind,
            ref=shipment.ref,
            etd=shipment.etd,
            eta=shipment.eta,
            planned_etd=planned_etd,
            planned_eta=planned_eta,
            next_sailing_etd=next_sailing,
            current_transit_days=transit,
            booked_party_id=booked,
            booking_number=booking.booking_number if booking else None,
            alternative=await self._alternative(shipment, booked)
            if kind in (ExceptionKind.ROLLED_CONTAINER, ExceptionKind.MISSED_CUTOFF)
            else None,
        )

    async def _alternative(
        self, shipment: Shipment, booked: uuid.UUID | None
    ) -> AlternativeQuote | None:
        """The best valid quote on the shipment's lane from someone other than the booked party."""
        if not shipment.pol or not shipment.pod:
            return None
        equipment = await self._equipment(shipment)
        if equipment is None:
            return None
        quotes = await self._u.freight.quotes.for_lane(
            origin=shipment.pol,
            destination=shipment.pod,
            equipment=equipment,
            statuses=[*QUOTE_STATUSES, FreightQuoteStatus.BOOKING_REQUESTED.value],
            shipment_id=shipment.id,
        )
        current = next(
            (
                q
                for q in quotes
                if q.shipment_id == shipment.id and q.status in CURRENT_QUOTE_STATUSES
            ),
            None,
        )
        others = [q for q in quotes if q.provider_party_id != booked and q.status in QUOTE_STATUSES]
        if current is not None:
            others = [q for q in others if q.provider_party_id != current.provider_party_id]
        if not others:
            return None
        lines = await self._u.freight.lines.for_quotes([q.id for q in others])
        comparison = compare_quotes(
            [quote_facts(q, lines.get(q.id, [])) for q in others],
            today=clock.now().date(),
        )
        if comparison.recommended is None:
            return None
        best = next(q for q in others if q.id == comparison.recommended)
        score = comparison.score(best.id)
        total, currency = score.landed.total, score.landed.currency
        assert total is not None
        assert currency is not None
        party = await self._u.shipments.parties.get_live(best.provider_party_id)
        extra = None
        if (
            current is not None
            and current.landed_amount is not None
            and current.landed_currency == currency
        ):
            extra = Money(total - current.landed_amount, currency)
        return AlternativeQuote(
            quote_id=best.id,
            provider_party_id=best.provider_party_id,
            provider_name=party.legal_name if party else "?",
            landed=Money(total, currency),
            transit_days=best.transit_days,
            extra_cost=extra,
        )

    async def _equipment(self, shipment: Shipment) -> str | None:
        for c in await self._u.shipments.containers.for_shipment(shipment.id):
            if c.size_type:
                return c.size_type
        quotes = await self._u.freight.quotes.search(
            QuoteFilters(shipment_id=shipment.id), cursor=None, limit=1
        )
        return quotes[0][0].equipment if quotes[0] else None

    # ================================================================ render

    async def _render(
        self,
        shipment: Shipment,
        facts: ExceptionFacts,
        options: builtins.list[RecoveryOption],
        *,
        use_writer: bool,
    ) -> tuple[builtins.list[dict[str, Any]], uuid.UUID | None]:
        slots: list[Slot] = []
        names: dict[uuid.UUID, str] = {}
        for option in options:
            for message in option.messages:
                party_id = self._party_for(message.recipient, message.party_id, shipment)
                if party_id is not None and party_id not in names:
                    party = await self._u.shipments.parties.get_live(party_id)
                    names[party_id] = party.legal_name if party else "?"
                slots.append(
                    Slot(
                        option=option.key,
                        recipient=message.recipient,
                        topic=message.topic,
                        name=names.get(party_id, "?") if party_id else "?",
                        values=self._template_values(shipment, facts, option),
                    )
                )
        request = WordingRequest(
            shipment_id=shipment.id,
            facts={k: str(v) for k, v in self._facts_json(facts).items() if v is not None},
            slots=slots,
        )
        if use_writer:
            wording = await self._writer.write(self._ctx, request)
        else:
            wording = await TemplateRecoveryWriter().write(self._ctx, request)
        stored: list[dict[str, Any]] = []
        for option in options:
            values = self._template_values(shipment, facts, option)
            messages = []
            for message in option.messages:
                subject, body = wording.texts[
                    (option.key.value, message.recipient.value, message.topic)
                ]
                messages.append(
                    {
                        "recipient": message.recipient.value,
                        "action_type": message.action_type.value,
                        "topic": message.topic,
                        "party_id": str(p)
                        if (p := self._party_for(message.recipient, message.party_id, shipment))
                        else None,
                        "subject": subject[:300],
                        "body": body[:20000],
                    }
                )
            if option.extra_cost is not None:
                cost: dict[str, str] | None = {
                    "amount": str(option.extra_cost.amount),
                    "currency": option.extra_cost.currency,
                }
                note = option.data.get("cost_basis", "difference")
            else:
                cost = None
                note = "none" if option.cost_known else "unknown"
            stored.append(
                {
                    "key": option.key.value,
                    "title": copy.RECOVERY_OPTIONS[option.key.value].format_map(_Safe(values)),
                    "detail": copy.RECOVERY_DETAILS[option.key.value].format_map(_Safe(values)),
                    "delay_days": option.delay_days,
                    "cost": cost,
                    "cost_note": note,
                    "buyer_impact": option.buyer_impact.value,
                    "new_eta": _iso(option.new_eta),
                    "messages": messages,
                    "tasks": [
                        {
                            "title": copy.RECOVERY_TASKS[t.topic].format_map(_Safe(values)),
                            "due_in_hours": t.due_in_hours,
                        }
                        for t in option.tasks
                    ],
                    "follow_up_hours": list(option.follow_up_hours),
                    "quote_id": str(option.quote_id) if option.quote_id else None,
                }
            )
        return stored, wording.ai_run_id

    @staticmethod
    def _party_for(
        role: MessageRecipientRole, party_id: uuid.UUID | None, shipment: Shipment
    ) -> uuid.UUID | None:
        if role is MessageRecipientRole.CUSTOMER:
            return shipment.customer_id
        return party_id

    @staticmethod
    def _template_values(
        shipment: Shipment, facts: ExceptionFacts, option: RecoveryOption
    ) -> dict[str, str]:
        alt = facts.alternative
        return {
            "ref": shipment.ref,
            "booking": facts.booking_number or shipment.ref,
            "eta": _date(option.new_eta or facts.eta),
            "days": str(option.delay_days) if option.delay_days is not None else "?",
            "provider": alt.provider_name if alt else "?",
            "amount": option.data.get("amount", ""),
            "hours": option.data.get("hours", ""),
            "origin": shipment.pol or "?",
            "destination": shipment.pod or "?",
            "equipment": "",
            "count": "",
        }

    def _summary(
        self, facts: ExceptionFacts, shipment: Shipment, alert: Alert | None = None
    ) -> str:
        d = alert.data if alert else {}
        values = _Safe(
            {
                "ref": shipment.ref,
                "booked": str(d.get("booked_vessel") or "?"),
                "vessel": str(d.get("new_vessel") or "?"),
                "cutoff": "cut-off",
                "location": "?",
                "hours": str(shipment.tracking_delay_hours),
            }
        )
        return copy.EXCEPTION_SUMMARIES[facts.kind.value].format_map(values)[:300]

    @staticmethod
    def _facts_json(facts: ExceptionFacts, alert: Alert | None = None) -> dict[str, Any]:
        out: dict[str, Any] = {
            "kind": facts.kind.value,
            "ref": facts.ref,
            "etd": _iso(facts.etd),
            "eta": _iso(facts.eta),
            "planned_etd": _iso(facts.planned_etd),
            "planned_eta": _iso(facts.planned_eta),
            "next_sailing_etd": _iso(facts.next_sailing_etd),
            "booking_number": facts.booking_number,
            "current_transit_days": facts.current_transit_days,
            "alternative_quote_id": str(facts.alternative.quote_id) if facts.alternative else None,
        }
        if alert is not None:
            out["alert"] = {k: v for k, v in alert.data.items() if isinstance(v, str | int | bool)}
        return out

    # ================================================================ choose

    async def choose(
        self,
        shipment_id: uuid.UUID,
        exception_id: uuid.UUID,
        body: ExceptionChoose,
        *,
        expected_version: int | None = None,
    ) -> ShipmentExceptionRead:
        shipment = await self._shipment(shipment_id)
        row = await self._exception(shipment_id, exception_id, lock=True)
        if expected_version is not None:
            ensure_version(expected_version, row.version)
        if row.status != ExceptionStatus.OPEN.value:
            raise ConflictError(
                copy.TRACKING["exception_closed"], details={"code": "exception_closed"}
            )
        option = next((o for o in row.options if o["key"] == body.option.value), None)
        if option is None:
            raise BadRequestError(copy.TRACKING["option_unknown"], details={"field": "option"})
        now = clock.now()
        approvals: list[str] = []
        skipped: list[dict[str, str]] = []
        for i, message in enumerate(option.get("messages", [])):
            outcome = await self._draft(shipment, row, option, message, i)
            if isinstance(outcome, str):
                approvals.append(outcome)
            else:
                skipped.append(outcome)
        tasks: list[str] = []
        for task in option.get("tasks", []):
            result = await self._coordinator.apply(
                shipment.id,
                TaskAdded(
                    task=TaskCreate.model_validate(
                        {
                            "title": task["title"],
                            "detail": option["title"],
                            "due_at": now + timedelta(hours=int(task["due_in_hours"])),
                            "subject_type": "shipment",
                            "subject_id": shipment.id,
                        }
                    ),
                    source=TaskSource.AI,
                    dedupe_key=f"exception:{row.id}:task:{option['key']}"[:200],
                ),
            )
            if result.subject_id is not None:
                tasks.append(str(result.subject_id))
        timers: list[str] = []
        for hours in option.get("follow_up_hours", []):
            timer = await self._u.shipments.timers.schedule(
                tenant_id=self._ctx.tenant_id,
                kind=TrackingTimerKind.EXCEPTION_FOLLOW_UP.value,
                subject_type=SHIPMENT_SUBJECT,
                subject_id=shipment.id,
                due_at=now + timedelta(hours=int(hours)),
                payload={"exception_id": str(row.id), "option": option["key"]},
                dedupe_key=f"exception:{row.id}:follow_up:{int(hours)}h",
            )
            timers.append(str(timer.id))
        row.status = ExceptionStatus.RESOLVED.value
        row.chosen_option = option["key"]
        row.chosen_by = self._ctx.actor_id
        row.chosen_at = now
        row.outcome = {
            "approval_ids": approvals,
            "task_ids": tasks,
            "timer_ids": timers,
            "skipped_messages": skipped,
        }
        row.version += 1
        row.updated_by = self._ctx.actor_id
        await self._u.tracking.exceptions.flush()
        await self._record(row, AuditAction.UPDATE, "shipment.exception_resolved")
        await self._u.tracking.exceptions.refresh(row)
        return to_read(row)

    async def _draft(
        self,
        shipment: Shipment,
        row: ShipmentException,
        option: dict[str, Any],
        message: dict[str, Any],
        index: int,
    ) -> str | dict[str, str]:
        party_id = uuid.UUID(message["party_id"]) if message.get("party_id") else None
        if party_id is None:
            return {"topic": message["topic"], "reason": "no_party"}
        contacts = [
            c for c in await self._u.tracking.contacts.for_party(party_id) if c.email is not None
        ]
        if not contacts:
            return {"topic": message["topic"], "reason": "no_contact"}
        contact = contacts[0]
        try:
            outcome = await self._approvals.propose(
                ProposalCreate(
                    automation=AutomationKey.LIVE_TRACKING,
                    action_type=message["action_type"],
                    summary=str(message["subject"])[:300],
                    subject_type=SHIPMENT_SUBJECT,
                    subject_id=shipment.id,
                    channel=Channel.EMAIL,
                    recipient_party_id=party_id,
                    recipient_contact_ids=[contact.id],
                    payload={"subject": message["subject"], "body": message["body"]},
                    reasoning={
                        "trigger": copy.RECOVERY_MESSAGES["reasoning_trigger"].format(
                            summary=row.summary
                        )[:2000],
                        "reasoning": copy.RECOVERY_MESSAGES["reasoning"],
                        "if_approved": copy.RECOVERY_MESSAGES["if_approved"].format(
                            name=contact.name
                        ),
                    },
                    dedupe_key=f"exception:{row.id}:{option['key']}:{index}"[:200],
                )
            )
        except (AppError, ValidationError) as exc:
            log.info(
                "recovery_message_not_drafted", exception_id=str(row.id), reason=str(exc)[:200]
            )
            return {"topic": message["topic"], "reason": "rejected"}
        return str(outcome.approval.id)

    # ================================================================ follow-ups (timer)

    async def follow_up_due(
        self, shipment_id: uuid.UUID, *, exception_id: uuid.UUID, key: str
    ) -> bool:
        shipment = await self._u.shipments.shipments.get_live(shipment_id)
        if shipment is None or shipment.status in TERMINAL_STATUSES:
            return False
        row = await self._u.tracking.exceptions.get_for_shipment(shipment_id, exception_id)
        if row is None or row.status != ExceptionStatus.RESOLVED.value:
            return False
        option = next((o for o in row.options if o["key"] == row.chosen_option), None)
        result = await self._coordinator.apply(
            shipment.id,
            TaskAdded(
                task=TaskCreate.model_validate(
                    {
                        "title": copy.RECOVERY_TASKS["follow_up"].format(ref=shipment.ref),
                        "detail": option["title"] if option else row.summary,
                        "subject_type": "shipment",
                        "subject_id": shipment.id,
                    }
                ),
                source=TaskSource.AI,
                dedupe_key=key[:200],
            ),
        )
        return result.changed

    # ================================================================ helpers

    async def _shipment(self, shipment_id: uuid.UUID) -> Shipment:
        shipment = await self._u.shipments.shipments.get_live(shipment_id)
        if shipment is None:
            raise NotFoundError(
                copy.SHIPMENT["not_found"], context={"shipment_id": str(shipment_id)}
            )
        return shipment

    async def _booking(self, shipment: Shipment) -> Booking | None:
        booking = await self._u.shipments.bookings.current_for(shipment.id)
        if booking is None or booking.status in DEAD_BOOKING_STATUSES:
            return None
        return booking

    async def _exception(
        self, shipment_id: uuid.UUID, exception_id: uuid.UUID, *, lock: bool = False
    ) -> ShipmentException:
        row = await self._u.tracking.exceptions.get_for_shipment(
            shipment_id, exception_id, lock=lock
        )
        if row is None:
            raise NotFoundError(copy.TRACKING["exception_not_found"])
        return row

    async def _record(self, row: ShipmentException, action: AuditAction, event: str) -> None:
        await self._u.tracking.audit.record(
            self._ctx,
            action=action,
            subject_type=SUBJECT,
            subject_id=row.id,
            summary=row.summary,
            changes={"status": {"to": row.status}, "chosen_option": {"to": row.chosen_option}},
        )
        await self._u.tracking.activity.append(
            self._ctx,
            type=event,
            subject_type=SHIPMENT_SUBJECT,
            subject_id=row.shipment_id,
            payload={
                "exception_id": str(row.id),
                "kind": row.kind,
                "status": row.status,
                "summary": row.summary,
                "chosen_option": row.chosen_option,
            },
        )


class _Safe(dict[str, str]):
    def __missing__(self, key: str) -> str:
        return "?"

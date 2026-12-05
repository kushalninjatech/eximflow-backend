"""Licence drawdowns from customs events (#116, ADR 0284).

An in-transaction subscriber to the customs module's domain events (ADR 0076's hooks): when
customs clears an export declaration (or the goods leave), each shipment line whose sales-order
line has a decision naming a licence draws that licence down, once: the value in the licence's
currency (the newest rate within 30 days) and the quantity in its unit, with `value_used` and
`quantity_used` raised under a row lock on the licence. A replayed event finds the line's live
drawdown and draws nothing. When an export declaration is cancelled and the shipment has no other
cleared export declaration, the drawdowns this hook wrote (`source = clearance`, ADR 0455) are
reversed (`reversed_at`) and the used amounts given back; a `manual` drawdown is left alone.
Audited on the licence with an `export_licence.*` event. Nothing is reported to an authority: this
is the register of what was used.

A line whose use can't be measured in the licence's terms (no price, no exchange rate within 30
days, a unit of another dimension) draws what can be measured and never fails quietly: the
licence gets an `export_licence.drawdown_unmeasured` event and the shipment a high-priority task
for its owner to record the rest by hand (once per licence and shipment line). Hooks run in a
savepoint and nothing retries them, so a log line alone would leave the register short.
"""

from __future__ import annotations

import uuid
from collections import defaultdict
from dataclasses import dataclass
from datetime import date
from decimal import Decimal
from typing import Any, Final

from app.core import clock, copy
from app.core.constants import ActorType, AuditAction, TradeDirection
from app.core.customs_constants import CustomsEffect
from app.core.diff import changes_between
from app.core.export_control_constants import DrawdownSource
from app.core.logging import get_logger
from app.core.record_constants import TaskPriority
from app.core.sales_constants import FX_MAX_AGE_DAYS
from app.core.shipment_constants import TaskAssigneeType, TaskSource, TaskStatus
from app.core.subjects import SubjectType
from app.core.tenancy import TenantContext
from app.models.audit import DomainEvent
from app.models.export_controls import ExportLicence, ExportLicenceDrawdown
from app.models.shipment import Shipment, ShipmentLine
from app.models.task import Task
from app.repositories import event_hooks
from app.repositories.activity import AuditRepository, EventRepository
from app.repositories.event_hooks import HookScope
from app.repositories.export_control_decisions import (
    ExportControlDecisionRepository,
    ExportControlLookups,
)
from app.repositories.identity import TenantRepository
from app.repositories.payments import FxRateRepository
from app.repositories.shipment import TaskRepository
from app.services.export_controls.decision_service import licence_fact, shipment_line_fact
from app.services.export_controls.evaluation import LineFact, licence_draw
from app.services.payments.matching import FxRate
from app.services.payments_support import tenant_today
from app.services.record_support import jsonable

log = get_logger("export_control_drawdowns")

HOOK_NAME: Final = "export_controls.drawdowns"
EVENT_TYPES: Final = frozenset(
    {"customs_declaration.event_recorded", "customs_declaration.cancelled"}
)
# Customs events after which the goods are free to go: the licence is used.
DRAWING_EFFECTS: Final = frozenset({CustomsEffect.CLEARED.value, CustomsEffect.EXITED.value})
SUBJECT: Final = "export_licence"
# What the hand-recording task is about inside its shipment (`tasks.subject_type`).
UNMEASURED_SUBJECT: Final = "export_licence_drawdown"
_TASK_FIELDS: Final = ("title", "detail", "assignee_user_id", "status", "priority")


def unmeasured_key(licence_id: uuid.UUID, shipment_line_id: uuid.UUID) -> str:
    """The hand-recording task's dedupe key: one per licence and shipment line."""
    return f"{UNMEASURED_SUBJECT}:{licence_id}:{shipment_line_id}"


def unmeasured_reasons(
    line: LineFact, licence: ExportLicence, value: Decimal | None, quantity: Decimal | None
) -> list[str]:
    """Why each amount the licence keeps (value in its currency, quantity in its unit) couldn't be
    measured for the line; empty when nothing is missing."""
    c = copy.EXPORT_CONTROL_CHECKS
    reasons: list[str] = []
    if licence.currency is not None and value is None:
        if line.value is None or line.currency is None:
            reasons.append(c["unmeasured_no_value"])
        else:
            reasons.append(
                c["unmeasured_no_rate"].format(
                    source=line.currency, target=licence.currency, days=FX_MAX_AGE_DAYS
                )
            )
    if licence.quantity_unit is not None and quantity is None:
        reasons.append(c["unmeasured_unit"].format(unit=line.unit, target=licence.quantity_unit))
    return reasons


@dataclass(frozen=True)
class DrawdownRepositories:
    decisions: ExportControlDecisionRepository
    lookups: ExportControlLookups
    fx_rates: FxRateRepository
    tenants: TenantRepository
    audit: AuditRepository
    events: EventRepository
    tasks: TaskRepository


class ExportLicenceDrawdownService:
    def __init__(self, ctx: TenantContext, repos: DrawdownRepositories) -> None:
        self._ctx = ctx
        # The hand-recording task is the system's (the person who recorded the clearance didn't
        # write it).
        self._system = ctx.model_copy(update={"actor_type": ActorType.SYSTEM, "actor_id": None})
        self._r = repos

    async def on_event(self, event: DomainEvent) -> int:
        """Draw down after an export declaration's clearance or exit; reverse after its
        cancellation. Returns how many drawdowns were written or reversed."""
        if event.subject_id is None:
            return 0
        declaration = await self._r.lookups.declaration(event.subject_id)
        if declaration is None or declaration.trade_direction != TradeDirection.EXPORT.value:
            return 0
        if event.type == "customs_declaration.event_recorded":
            if event.payload.get("effect") not in DRAWING_EFFECTS:
                return 0
            return await self.draw(declaration.shipment_id)
        if event.type == "customs_declaration.cancelled":
            if await self._r.lookups.cleared_exports(declaration.shipment_id):
                return 0  # another export declaration of the shipment was cleared: still used
            return await self.reverse(declaration.shipment_id)
        return 0

    async def draw(self, shipment_id: uuid.UUID) -> int:
        """Each of the shipment's lines with a licence decision draws that licence once."""
        shipment = await self._r.lookups.shipment(shipment_id)
        if shipment is None or shipment.trade_direction != TradeDirection.EXPORT.value:
            return 0
        lines = await self._r.lookups.shipment_lines(shipment.id)
        sources = await self._r.lookups.order_lines_by_id(
            [ln.sales_order_line_id for ln in lines if ln.sales_order_line_id is not None]
        )
        decisions = await self._r.decisions.for_lines(sorted(sources))
        by_line: dict[uuid.UUID, list[uuid.UUID]] = defaultdict(list)
        for d in decisions:
            if d.licence_id is not None:
                by_line[d.sales_order_line_id].append(d.licence_id)
        wanted = [
            (ln, licence_id)
            for ln in lines
            if ln.sales_order_line_id is not None
            for licence_id in by_line.get(ln.sales_order_line_id, [])
        ]
        if not wanted:
            return 0
        # Lock first (in id order), then look: a replayed event waits here and then finds the
        # drawdowns the first one wrote.
        licences = await self._r.lookups.licences([lic for _, lic in wanted], lock=True)
        drawn = {
            (d.licence_id, d.shipment_line_id)
            for d in await self._r.lookups.live_drawdowns(shipment.id)
        }
        # A clearance drawdown a person gave back (#510, ADR 0455 §5) is never drawn again: a
        # later exit or a replayed clearance leaves it to the person to record the right use.
        drawn |= await self._r.lookups.given_back_by_hand(shipment.id)
        orders = await self._r.lookups.orders(sorted({s.sales_order_id for s in sources.values()}))
        tenant = await self._r.tenants.get(self._ctx.tenant_id)
        today = tenant_today(tenant)
        rates = await self._rates(
            [
                *(ln.value_currency for ln in lines),
                *(o.currency for o in orders.values()),
                *(lic.currency for lic in licences.values()),
            ],
            today,
        )
        written: dict[uuid.UUID, list[ExportLicenceDrawdown]] = defaultdict(list)
        for line, licence_id in wanted:
            licence = licences.get(licence_id)
            if licence is None or (licence_id, line.id) in drawn:
                continue
            source = sources[line.sales_order_line_id] if line.sales_order_line_id else None
            order = orders.get(source.sales_order_id) if source is not None else None
            fact = shipment_line_fact(line, source, order.currency if order else None)
            draw = licence_draw(fact, licence_fact(licence, today), rates, today)
            value = draw.value if draw.value is not None and draw.value > 0 else None
            quantity = draw.quantity if draw.quantity is not None and draw.quantity > 0 else None
            reasons = unmeasured_reasons(fact, licence, value, quantity)
            if reasons:
                # Draw what can be measured; the rest is a person's job, said out loud.
                await self._unmeasured(
                    licence, shipment, line, reasons, drew=bool(value or quantity)
                )
            if value is None and quantity is None:
                continue
            row = await self._r.lookups.add_drawdown(
                ExportLicenceDrawdown(
                    tenant_id=self._ctx.tenant_id,
                    licence_id=licence.id,
                    shipment_id=shipment.id,
                    shipment_line_id=line.id,
                    quantity=quantity,
                    value=value,
                    currency=licence.currency if value is not None else None,
                    created_by=self._ctx.actor_id,
                    source=DrawdownSource.CLEARANCE.value,
                )
            )
            drawn.add((licence.id, line.id))
            written[licence.id].append(row)
        for licence_id, rows in written.items():
            await self._apply(licences[licence_id], shipment, rows, sign=Decimal(1))
        return sum(len(rows) for rows in written.values())

    async def reverse(self, shipment_id: uuid.UUID) -> int:
        """Reverse the shipment's live drawdowns and give the amounts back to their licences."""
        shipment = await self._r.lookups.shipment(shipment_id)
        if shipment is None:
            return 0
        # Only what this hook drew (`clearance`): a drawdown recorded any other way is never given
        # back here (ADR 0455).
        live = await self._r.lookups.live_drawdowns(shipment.id, source=DrawdownSource.CLEARANCE)
        if not live:
            return 0
        licences = await self._r.lookups.licences([d.licence_id for d in live], lock=True)
        # Read again under the locks: a concurrent reversal may have taken some already.
        live = await self._r.lookups.live_drawdowns(shipment.id, source=DrawdownSource.CLEARANCE)
        at = clock.now()
        by_licence: dict[uuid.UUID, list[ExportLicenceDrawdown]] = defaultdict(list)
        for d in live:
            d.reversed_at = at
            by_licence[d.licence_id].append(d)
        await self._r.lookups.flush()
        for licence_id, rows in by_licence.items():
            await self._apply(licences[licence_id], shipment, rows, sign=Decimal(-1))
        return len(live)

    # ---------------------------------------------------------------- helpers

    async def _unmeasured(
        self,
        licence: ExportLicence,
        shipment: Shipment,
        line: ShipmentLine,
        reasons: list[str],
        *,
        drew: bool,
    ) -> None:
        """A licence event and a task on the shipment for its owner: record by hand what the
        line used of the licence. Once per licence and line (a replayed event adds nothing)."""
        key = unmeasured_key(licence.id, line.id)
        if await self._r.tasks.get_by_dedupe_key(key) is not None:
            return
        c = copy.EXPORT_CONTROL_CHECKS
        why = "; ".join(reasons)
        log.warning(
            "export_licence_drawdown_unmeasured",
            licence_id=str(licence.id),
            shipment_line_id=str(line.id),
            reasons=reasons,
        )
        await self._r.events.append(
            self._ctx,
            type="export_licence.drawdown_unmeasured",
            subject_type=SUBJECT,
            subject_id=licence.id,
            payload={
                "licence_id": str(licence.id),
                "number": licence.number,
                "regime": licence.regime,
                "shipment_id": str(shipment.id),
                "shipment_line_id": str(line.id),
                "line_no": line.line_no,
                "partly_drawn": drew,
                "reasons": reasons,
            },
        )
        task = await self._r.tasks.add(
            Task(
                tenant_id=self._ctx.tenant_id,
                record_type=SubjectType.SHIPMENT.value,
                record_id=shipment.id,
                shipment_id=shipment.id,
                subject_type=UNMEASURED_SUBJECT,
                subject_id=licence.id,
                title=c["unmeasured_title"].format(number=licence.number, ref=shipment.ref)[:300],
                detail=c["unmeasured_detail"].format(
                    line_no=line.line_no,
                    number=licence.number,
                    why=why,
                    drawn=c["unmeasured_partly" if drew else "unmeasured_nothing"],
                ),
                assignee_type=TaskAssigneeType.HUMAN.value,
                assignee_user_id=shipment.owner_user_id,
                status=TaskStatus.OPEN.value,
                priority=TaskPriority.HIGH.value,
                source=TaskSource.TIMER.value,
                dedupe_key=key,
            )
        )
        snapshot = {f: jsonable(getattr(task, f)) for f in _TASK_FIELDS}
        await self._r.audit.record(
            self._system,
            action=AuditAction.CREATE,
            subject_type=SubjectType.TASK.value,
            subject_id=task.id,
            summary=task.title[:500],
            changes=changes_between({}, snapshot),
        )
        await self._r.events.append(
            self._system,
            type="task.created",
            subject_type=SubjectType.TASK.value,
            subject_id=task.id,
            payload={
                "task_id": str(task.id),
                "title": task.title,
                "status": task.status,
                "assignee_user_id": str(task.assignee_user_id) if task.assignee_user_id else None,
                "record_type": task.record_type,
                "record_id": str(task.record_id),
                "fields": sorted(_TASK_FIELDS),
                "actor": ActorType.SYSTEM.value,
            },
        )

    async def _apply(
        self,
        licence: ExportLicence,
        shipment: Shipment,
        rows: list[ExportLicenceDrawdown],
        *,
        sign: Decimal,
    ) -> None:
        value = sum((r.value or Decimal(0) for r in rows), Decimal(0)) * sign
        quantity = sum((r.quantity or Decimal(0) for r in rows), Decimal(0)) * sign
        before = {"value_used": licence.value_used, "quantity_used": licence.quantity_used}
        # Never below zero (a drawdown recorded by hand before #116 may have been given back).
        licence.value_used = max(licence.value_used + value, Decimal(0))
        licence.quantity_used = max(licence.quantity_used + quantity, Decimal(0))
        licence.version += 1
        licence.updated_by = self._ctx.actor_id
        await self._r.lookups.flush()
        changes = {
            k: {"from": jsonable(v), "to": jsonable(getattr(licence, k))}
            for k, v in before.items()
            if v != getattr(licence, k)
        }
        drawing = sign > 0
        await self._r.audit.record(
            self._ctx,
            action=AuditAction.UPDATE,
            subject_type=SUBJECT,
            subject_id=licence.id,
            summary=copy.EXPORT_CONTROL_CHECKS["drawn" if drawing else "drawdown_reversed"].format(
                number=licence.number, ref=shipment.ref
            )[:500],
            changes=changes or None,
        )
        payload: dict[str, Any] = {
            "licence_id": str(licence.id),
            "number": licence.number,
            "regime": licence.regime,
            "shipment_id": str(shipment.id),
            "drawdown_ids": [str(r.id) for r in rows],
            "value": jsonable(abs(value)) if value else None,
            "currency": licence.currency if value else None,
            "quantity": jsonable(abs(quantity)) if quantity else None,
            "quantity_unit": licence.quantity_unit if quantity else None,
        }
        await self._r.events.append(
            self._ctx,
            type="export_licence.drawn" if drawing else "export_licence.drawdown_reversed",
            subject_type=SUBJECT,
            subject_id=licence.id,
            payload=payload,
        )

    async def _rates(self, currencies: list[str | None], on: date) -> list[FxRate]:
        wanted = sorted({c for c in currencies if c})
        if len(wanted) < 2:
            return []
        rows = await self._r.fx_rates.around(wanted, on=on, max_age_days=FX_MAX_AGE_DAYS)
        return [FxRate(r.base, r.quote, r.rate_date, r.rate, r.id) for r in rows]


def build(scope: HookScope, ctx: TenantContext) -> ExportLicenceDrawdownService:
    """The service on the event's own session (hooks never open one)."""
    return ExportLicenceDrawdownService(
        ctx,
        DrawdownRepositories(
            decisions=scope.repo(ExportControlDecisionRepository),
            lookups=scope.repo(ExportControlLookups),
            fx_rates=scope.repo(FxRateRepository),
            tenants=scope.repo(TenantRepository),
            audit=scope.repo(AuditRepository),
            events=scope.repo(EventRepository),
            tasks=scope.repo(TaskRepository),
        ),
    )


async def _hook(scope: HookScope, ctx: TenantContext, event: DomainEvent) -> None:
    count = await build(scope, ctx).on_event(event)
    if count:
        log.info(
            "export_licence_drawdowns",
            declaration_id=str(event.subject_id),
            event_type=event.type,
            count=count,
        )


def install() -> None:
    """Called at app and worker start-up (idempotent)."""
    event_hooks.register(HOOK_NAME, EVENT_TYPES, _hook)

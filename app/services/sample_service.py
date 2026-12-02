"""Sample requests and dispatch (ADR 0137; SMP-01..05).

A buyer asks to try a product: the sample is requested (from an enquiry or a party), prepared,
dispatched by courier with a tracking number, and the buyer approves or rejects it. Dispatching
schedules a feedback reminder (`sample.feedback_due`, 09:00 in the workspace's time zone on the
due date) that puts a task on the sample if no feedback was recorded by then. An approved sample
is converted to a draft quotation with the quantities the buyer will order.

What a sample cost us (goods and courier) is cost data: only roles that may see costs read it
(ADR 0025). Every write is audited with field changes and emits a `sample.*` event (events carry
no costs). Writes to an existing sample take `If-Match`.
"""

from __future__ import annotations

import builtins
import uuid
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import UTC, date, datetime, time, timedelta
from decimal import Decimal
from typing import Any, Protocol
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from app.core import clock, copy
from app.core.constants import AuditAction, PartyRole
from app.core.diff import changes_between
from app.core.exceptions import ConflictError, NotFoundError, UnprocessableError
from app.core.http import ensure_version
from app.core.permissions import Permission
from app.core.sell_constants import (
    DEFAULT_FEEDBACK_DAYS,
    SAMPLE_CLOSED,
    SAMPLE_EDITABLE,
    SAMPLE_FEEDBACK_TIMER,
    SAMPLE_SERIES,
    SAMPLE_SUBJECT,
    SAMPLE_TRANSITIONS,
    SampleFeedback,
    SampleStatus,
)
from app.core.tenancy import TenantContext
from app.models.sample import Sample, SampleLine
from app.repositories.activity import AuditRepository, EventRepository
from app.repositories.orders import OrderLookupRepository
from app.repositories.reliability import TimerRepository
from app.repositories.samples import (
    SampleFilters,
    SampleLineRepository,
    SampleLookupRepository,
    SampleRepository,
)
from app.schemas.orders import QuotationCreate, QuotationDetail, QuotationLineIn
from app.schemas.pagination import Page
from app.schemas.sample import (
    SampleConversion,
    SampleConvert,
    SampleCreate,
    SampleDispatch,
    SampleFeedbackIn,
    SampleLineIn,
    SampleLineRead,
    SampleRead,
    SampleTransition,
    SampleUpdate,
)
from app.services.numbering_service import NumberingService
from app.services.record_support import ensure_can_see_archived

FEEDBACK_HOUR = time(9, 0)
COST_KEYS = frozenset({"cost_currency", "goods_cost", "courier_cost", "total_cost"})


class QuotationDrafter(Protocol):
    """Drafts a quotation (the quotation service): the manual twin of every quotation."""

    async def create(self, data: QuotationCreate) -> QuotationDetail: ...


@dataclass(frozen=True)
class SampleRepositories:
    samples: SampleRepository
    lines: SampleLineRepository
    lookups: SampleLookupRepository
    orders: OrderLookupRepository
    timers: TimerRepository
    audit: AuditRepository
    events: EventRepository


def feedback_due(day: date, zone: str | None) -> datetime:
    """09:00 on the day in the workspace's time zone, as UTC."""
    try:
        tz = ZoneInfo(zone or "UTC")
    except (ZoneInfoNotFoundError, ValueError):
        tz = ZoneInfo("UTC")
    return datetime.combine(day, FEEDBACK_HOUR, tzinfo=tz).astimezone(UTC)


def feedback_key(sample_id: uuid.UUID, day: date) -> str:
    return f"{SAMPLE_FEEDBACK_TIMER}:{sample_id}:{day.isoformat()}"


def _label(status: str) -> str:
    return copy.SAMPLE_STATUS_LABELS.get(status, status)


class SampleService:
    def __init__(
        self,
        ctx: TenantContext,
        repos: SampleRepositories,
        numbering: NumberingService,
        *,
        costs_visible: bool,
        permissions: frozenset[Permission] = frozenset(),
        quotations: QuotationDrafter | None = None,
    ) -> None:
        self._ctx = ctx
        self._r = repos
        self._numbering = numbering
        self._costs_visible = costs_visible
        self._permissions = permissions
        self._quotations = quotations

    # ------------------------------------------------------------ reads

    async def list(
        self,
        *,
        status: SampleStatus | None = None,
        customer_id: uuid.UUID | None = None,
        requirement_id: uuid.UUID | None = None,
        q: str | None = None,
        include_archived: bool = False,
        cursor: str | None = None,
        limit: int | None = None,
    ) -> Page[SampleRead]:
        ensure_can_see_archived(self._permissions, include_archived)
        rows, next_cursor = await self._r.samples.search(
            SampleFilters(
                status=status.value if status else None,
                customer_id=customer_id,
                requirement_id=requirement_id,
                q=q,
                include_archived=include_archived,
            ),
            cursor=cursor,
            limit=limit,
        )
        return Page(items=await self._reads(rows), next_cursor=next_cursor)

    async def get(self, sample_id: uuid.UUID) -> SampleRead:
        return (await self._reads([await self._require(sample_id)]))[0]

    # ------------------------------------------------------------ writes

    async def create(self, data: SampleCreate) -> SampleRead:
        await self._customer(data.customer_id)
        if data.requirement_id is not None:
            await self._requirement(data.requirement_id, data.customer_id)
        await self._products(data.lines)
        self._check_costs(data.cost_currency, data.goods_cost, data.courier_cost)
        requested = data.requested_on or clock.now().date()
        if data.required_by is not None and data.required_by < requested:
            raise UnprocessableError(
                copy.SAMPLES["required_before_request"], details={"code": "required_before_request"}
            )
        sample = await self._r.samples.add(
            Sample(
                tenant_id=self._ctx.tenant_id,
                ref=await self._numbering.next(SAMPLE_SERIES),
                status=SampleStatus.REQUESTED.value,
                customer_id=data.customer_id,
                requirement_id=data.requirement_id,
                requested_on=requested,
                required_by=data.required_by,
                purpose=data.purpose,
                ship_to=data.ship_to,
                notes=data.notes,
                cost_currency=data.cost_currency,
                goods_cost=data.goods_cost,
                courier_cost=data.courier_cost,
                version=1,
                created_by=self._ctx.actor_id,
                updated_by=self._ctx.actor_id,
            )
        )
        await self._r.lines.replace(sample.id, self._line_rows(sample.id, data.lines))
        await self._log(
            sample,
            AuditAction.CREATE,
            copy.SAMPLES["created"].format(ref=sample.ref),
            "sample.created",
            changes={"status": {"from": None, "to": sample.status}},
        )
        return await self._fresh(sample)

    async def update(
        self, sample_id: uuid.UUID, data: SampleUpdate, *, expected_version: int
    ) -> SampleRead:
        sample = await self._writable(sample_id, expected_version)
        touched = data.model_fields_set
        request_fields = {"required_by", "purpose", "ship_to", "lines"}
        if touched & request_fields and sample.status not in SAMPLE_EDITABLE:
            raise ConflictError(
                copy.SAMPLES["not_editable"].format(status=_label(sample.status).lower()),
                details={"code": "sample_not_editable", "status": sample.status},
            )
        if sample.status in SAMPLE_CLOSED and touched - {"notes"}:
            raise ConflictError(
                copy.SAMPLES["not_editable"].format(status=_label(sample.status).lower()),
                details={"code": "sample_not_editable", "status": sample.status},
            )
        before = self._audit_view(sample)
        values = data.model_dump(exclude_unset=True, exclude={"lines"})
        for field, value in values.items():
            setattr(sample, field, value)
        self._check_costs(sample.cost_currency, sample.goods_cost, sample.courier_cost)
        if sample.required_by is not None and sample.required_by < sample.requested_on:
            raise UnprocessableError(
                copy.SAMPLES["required_before_request"], details={"code": "required_before_request"}
            )
        if "feedback_due_on" in touched:
            await self._reschedule_feedback(sample)
        changes = changes_between(before, self._audit_view(sample))
        if data.lines is not None:
            await self._products(data.lines)
            await self._r.lines.replace(sample.id, self._line_rows(sample.id, data.lines))
            changes["lines"] = {"from": "replaced", "to": len(data.lines)}
        self._touch(sample)
        await self._log(
            sample,
            AuditAction.UPDATE,
            copy.SAMPLES["updated"].format(ref=sample.ref),
            "sample.updated",
            changes=changes,
            payload={"fields": sorted(k for k in changes if k not in COST_KEYS)},
        )
        return await self._fresh(sample)

    async def transition(
        self, sample_id: uuid.UUID, data: SampleTransition, *, expected_version: int | None
    ) -> SampleRead:
        sample = await self._writable(sample_id, expected_version)
        target = SampleStatus(data.to)
        self._ensure_transition(sample, target)
        if target is SampleStatus.CANCELLED and not data.reason:
            raise ConflictError(
                copy.SAMPLES["reason_required"], details={"code": "reason_required"}
            )
        before = sample.status
        sample.status = target.value
        if target is SampleStatus.PREPARED:
            sample.prepared_on = clock.now().date()
        elif target is SampleStatus.REQUESTED:
            sample.prepared_on = None
        if data.reason:
            sample.status_reason = data.reason
        self._touch(sample)
        await self._log(
            sample,
            AuditAction.UPDATE,
            copy.SAMPLES["moved"].format(ref=sample.ref, status=_label(target.value).lower()),
            f"sample.{target.value}",
            changes={"status": {"from": before, "to": target.value}},
            payload={"from": before, "to": target.value, "reason": data.reason},
        )
        return await self._fresh(sample)

    async def dispatch(
        self, sample_id: uuid.UUID, data: SampleDispatch, *, expected_version: int | None
    ) -> SampleRead:
        sample = await self._writable(sample_id, expected_version)
        if sample.status not in SAMPLE_EDITABLE:
            raise ConflictError(
                copy.SAMPLES["dispatch_status"], details={"code": "sample_not_dispatchable"}
            )
        today = clock.now().date()
        dispatched = data.dispatched_on or today
        if dispatched > today:
            raise UnprocessableError(
                copy.SAMPLES["dispatch_future"], details={"code": "dispatch_future"}
            )
        if dispatched < sample.requested_on:
            raise UnprocessableError(
                copy.SAMPLES["dispatch_before_request"], details={"code": "dispatch_before_request"}
            )
        due = data.feedback_due_on or dispatched + timedelta(days=DEFAULT_FEEDBACK_DAYS)
        if due < dispatched:
            raise UnprocessableError(
                copy.SAMPLES["feedback_due_before_dispatch"],
                details={"code": "feedback_due_before_dispatch"},
            )
        before = self._audit_view(sample)
        if data.courier_cost is not None:
            sample.courier_cost = data.courier_cost
        if data.cost_currency is not None:
            sample.cost_currency = data.cost_currency
        self._check_costs(sample.cost_currency, sample.goods_cost, sample.courier_cost)
        sample.status = SampleStatus.DISPATCHED.value
        sample.courier_name = data.courier_name
        sample.tracking_number = data.tracking_number
        sample.dispatched_on = dispatched
        sample.feedback_due_on = due
        self._touch(sample)
        await self._reschedule_feedback(sample)
        await self._log(
            sample,
            AuditAction.UPDATE,
            copy.SAMPLES["dispatched"].format(
                ref=sample.ref, courier=data.courier_name, tracking=data.tracking_number or "-"
            ),
            "sample.dispatched",
            changes=changes_between(before, self._audit_view(sample)),
            payload={
                "courier": data.courier_name,
                "tracking_number": data.tracking_number,
                "dispatched_on": dispatched.isoformat(),
                "feedback_due_on": due.isoformat(),
            },
        )
        return await self._fresh(sample)

    async def feedback(
        self, sample_id: uuid.UUID, data: SampleFeedbackIn, *, expected_version: int | None
    ) -> SampleRead:
        sample = await self._writable(sample_id, expected_version)
        if sample.status != SampleStatus.DISPATCHED.value:
            raise ConflictError(
                copy.SAMPLES["feedback_status"], details={"code": "sample_not_dispatched"}
            )
        today = clock.now().date()
        received = data.received_on or today
        if received > today:
            raise UnprocessableError(
                copy.SAMPLES["feedback_future"], details={"code": "feedback_future"}
            )
        if sample.dispatched_on is not None and received < sample.dispatched_on:
            raise UnprocessableError(
                copy.SAMPLES["feedback_before_dispatch"],
                details={"code": "feedback_before_dispatch"},
            )
        target = (
            SampleStatus.APPROVED
            if data.outcome is SampleFeedback.APPROVED
            else SampleStatus.REJECTED
        )
        self._ensure_transition(sample, target)
        before = self._audit_view(sample)
        sample.status = target.value
        sample.feedback_outcome = data.outcome.value
        sample.feedback_notes = data.notes
        sample.feedback_on = received
        self._touch(sample)
        # The reminder has nothing left to ask.
        await self._r.timers.cancel_for_subject(SAMPLE_SUBJECT, sample.id)
        await self._log(
            sample,
            AuditAction.UPDATE,
            copy.SAMPLES["feedback"].format(ref=sample.ref, outcome=data.outcome.value),
            "sample.feedback_recorded",
            changes=changes_between(before, self._audit_view(sample)),
            payload={"outcome": data.outcome.value, "received_on": received.isoformat()},
        )
        return await self._fresh(sample)

    async def convert(
        self, sample_id: uuid.UUID, data: SampleConvert, *, expected_version: int | None
    ) -> SampleConversion:
        if self._quotations is None:  # pragma: no cover - wired in deps
            raise RuntimeError("converting a sample needs the quotation service")
        sample = await self._writable(sample_id, expected_version)
        if sample.status != SampleStatus.APPROVED.value:
            raise ConflictError(
                copy.SAMPLES["convert_status"], details={"code": "sample_not_approved"}
            )
        lines = {ln.id: ln for ln in (await self._r.lines.for_samples([sample.id]))[sample.id]}
        quote_lines: list[QuotationLineIn] = []
        for item in data.lines:
            line = lines.get(item.sample_line_id)
            if line is None:
                raise UnprocessableError(
                    copy.SAMPLES["convert_line_unknown"].format(line=item.sample_line_id),
                    details={"code": "sample_line_unknown"},
                )
            if line.product_id is None:
                raise UnprocessableError(
                    copy.SAMPLES["convert_needs_product"].format(line=line.line_no),
                    details={"code": "sample_line_no_product", "line_no": line.line_no},
                )
            quote_lines.append(
                QuotationLineIn(
                    product_id=line.product_id,
                    description=line.description,
                    quantity=item.quantity,
                    unit=item.unit or line.unit,
                    unit_price=item.unit_price,
                )
            )
        quotation = await self._quotations.create(
            QuotationCreate(
                customer_id=sample.customer_id,
                requirement_id=sample.requirement_id,
                currency=data.currency,
                incoterm=data.incoterm,
                incoterm_place=data.incoterm_place,
                valid_until=data.valid_until,
                notes=copy.SAMPLES["converted"].format(ref=sample.ref, quotation="")[:200],
                lines=quote_lines,
            )
        )
        before = self._audit_view(sample)
        sample.status = SampleStatus.CONVERTED.value
        sample.quotation_id = quotation.id
        self._touch(sample)
        await self._log(
            sample,
            AuditAction.UPDATE,
            copy.SAMPLES["converted"].format(ref=sample.ref, quotation=quotation.ref),
            "sample.converted",
            changes=changes_between(before, self._audit_view(sample)),
            payload={"quotation_id": str(quotation.id), "quotation_ref": quotation.ref},
        )
        return SampleConversion(
            sample=await self._fresh(sample), quotation_id=quotation.id, quotation_ref=quotation.ref
        )

    async def archive(self, sample_id: uuid.UUID, *, expected_version: int) -> None:
        """Only a sample still at `requested` is archived; one further along is cancelled."""
        sample = await self._require(sample_id, lock=True)
        if sample.archived_at is not None:
            raise ConflictError(
                copy.RECORDS["subject_archived"], details={"code": "subject_archived"}
            )
        if sample.status != SampleStatus.REQUESTED.value:
            raise ConflictError(
                copy.SAMPLES["not_a_draft"],
                details={"code": "not_a_draft", "status": sample.status},
            )
        ensure_version(expected_version, sample.version)
        sample.archived_at = clock.now()
        self._touch(sample)
        await self._r.timers.cancel_for_subject(SAMPLE_SUBJECT, sample.id)
        await self._log(
            sample,
            AuditAction.ARCHIVE,
            copy.SAMPLES["archived"].format(ref=sample.ref),
            "sample.archived",
            changes={"archived_at": {"from": None, "to": sample.archived_at.isoformat()}},
        )

    # ------------------------------------------------------------ helpers

    async def _fresh(self, sample: Sample) -> SampleRead:
        """The sample as stored after a write (server-side timestamps reloaded)."""
        await self._r.samples.flush()
        await self._r.samples.refresh(sample)
        return (await self._reads([sample]))[0]

    async def _require(self, sample_id: uuid.UUID, *, lock: bool = False) -> Sample:
        row = await (self._r.samples.locked(sample_id) if lock else self._r.samples.get(sample_id))
        if row is None:
            raise NotFoundError(copy.SAMPLES["not_found"], context={"sample_id": str(sample_id)})
        return row

    async def _writable(self, sample_id: uuid.UUID, expected_version: int | None) -> Sample:
        """Order of answers (ADR 0074): 404, archived (409), then the version (412)."""
        sample = await self._require(sample_id, lock=True)
        if sample.archived_at is not None:
            raise ConflictError(
                copy.RECORDS["subject_archived"], details={"code": "subject_archived"}
            )
        if expected_version is not None:
            ensure_version(expected_version, sample.version)
        return sample

    def _ensure_transition(self, sample: Sample, target: SampleStatus) -> None:
        current = SampleStatus(sample.status)
        if target not in SAMPLE_TRANSITIONS.get(current, frozenset()):
            raise ConflictError(
                copy.SAMPLES["bad_transition"].format(
                    current=_label(current.value).lower(), target=_label(target.value).lower()
                ),
                details={"code": "bad_transition", "from": current.value, "to": target.value},
            )

    async def _customer(self, customer_id: uuid.UUID) -> None:
        found = (await self._r.orders.parties([customer_id])).get(customer_id)
        if found is None:
            raise UnprocessableError(
                copy.SAMPLES["customer_not_found"], details={"code": "customer_not_found"}
            )
        if PartyRole.CUSTOMER.value not in found.roles:
            raise UnprocessableError(
                copy.SAMPLES["not_a_customer"].format(name=found.name),
                details={"code": "not_a_customer"},
            )

    async def _requirement(self, requirement_id: uuid.UUID, customer_id: uuid.UUID) -> None:
        exists, owner = await self._r.lookups.requirement_customer(requirement_id)
        if not exists:
            raise UnprocessableError(
                copy.SAMPLES["requirement_not_found"], details={"code": "requirement_not_found"}
            )
        if owner is not None and owner != customer_id:
            raise UnprocessableError(
                copy.SAMPLES["requirement_other_customer"],
                details={"code": "requirement_other_customer"},
            )

    async def _products(self, lines: Sequence[SampleLineIn]) -> None:
        ids = [ln.product_id for ln in lines if ln.product_id is not None]
        live = await self._r.orders.live_products(ids)
        for no, ln in enumerate(lines, start=1):
            if ln.product_id is not None and ln.product_id not in live:
                raise UnprocessableError(
                    copy.SAMPLES["product_not_found"].format(n=no),
                    details={"code": "product_not_found", "line_no": no},
                )

    @staticmethod
    def _check_costs(currency: str | None, goods: Decimal | None, courier: Decimal | None) -> None:
        if (goods is not None or courier is not None) and currency is None:
            raise UnprocessableError(
                copy.SAMPLES["costs_currency"], details={"code": "cost_currency_required"}
            )

    def _line_rows(
        self, sample_id: uuid.UUID, lines: Sequence[SampleLineIn]
    ) -> builtins.list[SampleLine]:
        return [
            SampleLine(
                tenant_id=self._ctx.tenant_id,
                sample_id=sample_id,
                line_no=no,
                product_id=ln.product_id,
                description=ln.description,
                quantity=ln.quantity,
                unit=ln.unit,
                notes=ln.notes,
            )
            for no, ln in enumerate(lines, start=1)
        ]

    async def _reschedule_feedback(self, sample: Sample) -> None:
        """One pending reminder per sample, at its current due date (a stale one does nothing)."""
        await self._r.timers.cancel_for_subject(SAMPLE_SUBJECT, sample.id)
        if sample.status != SampleStatus.DISPATCHED.value or sample.feedback_due_on is None:
            return
        zone = await self._r.lookups.tenant_timezone(self._ctx.tenant_id)
        await self._r.timers.schedule(
            tenant_id=self._ctx.tenant_id,
            kind=SAMPLE_FEEDBACK_TIMER,
            subject_type=SAMPLE_SUBJECT,
            subject_id=sample.id,
            due_at=feedback_due(sample.feedback_due_on, zone),
            payload={"feedback_due_on": sample.feedback_due_on.isoformat()},
            dedupe_key=feedback_key(sample.id, sample.feedback_due_on),
            rearm=True,
        )

    def _touch(self, sample: Sample) -> None:
        sample.version += 1
        sample.updated_by = self._ctx.actor_id

    @staticmethod
    def _audit_view(sample: Sample) -> dict[str, Any]:
        """The fields a history entry compares (costs included: audit needs `audit:read`)."""
        return {
            key: (
                value.isoformat()
                if isinstance(value, date)
                else format(value, "f")
                if isinstance(value, Decimal)
                else value
            )
            for key, value in (
                ("status", sample.status),
                ("required_by", sample.required_by),
                ("purpose", sample.purpose),
                ("ship_to", sample.ship_to),
                ("notes", sample.notes),
                ("courier_name", sample.courier_name),
                ("tracking_number", sample.tracking_number),
                ("dispatched_on", sample.dispatched_on),
                ("feedback_due_on", sample.feedback_due_on),
                ("feedback_outcome", sample.feedback_outcome),
                ("feedback_on", sample.feedback_on),
                ("quotation_id", str(sample.quotation_id) if sample.quotation_id else None),
                ("cost_currency", sample.cost_currency),
                ("goods_cost", sample.goods_cost),
                ("courier_cost", sample.courier_cost),
            )
        }

    async def _log(
        self,
        sample: Sample,
        action: AuditAction,
        summary: str,
        event: str,
        *,
        changes: dict[str, Any] | None = None,
        payload: dict[str, Any] | None = None,
    ) -> None:
        await self._r.samples.flush()
        await self._r.audit.record(
            self._ctx,
            action=action,
            subject_type=SAMPLE_SUBJECT,
            subject_id=sample.id,
            summary=summary[:500],
            changes=changes or None,
        )
        # Events reach the workspace-wide activity feed: never costs (ADR 0025).
        await self._r.events.append(
            self._ctx,
            type=event,
            subject_type=SAMPLE_SUBJECT,
            subject_id=sample.id,
            payload={"ref": sample.ref, "status": sample.status, **(payload or {})},
        )

    async def _reads(self, rows: builtins.list[Sample]) -> builtins.list[SampleRead]:
        if not rows:
            return []
        lines = await self._r.lines.for_samples([r.id for r in rows])
        names = await self._r.orders.parties([r.customer_id for r in rows])
        quotes = await self._r.lookups.quotation_refs(
            [r.quotation_id for r in rows if r.quotation_id is not None]
        )
        out: builtins.list[SampleRead] = []
        for r in rows:
            party = names.get(r.customer_id)
            visible = self._costs_visible
            total = (
                (r.goods_cost or Decimal(0)) + (r.courier_cost or Decimal(0))
                if r.cost_currency is not None
                else None
            )
            out.append(
                SampleRead(
                    id=r.id,
                    ref=r.ref,
                    status=SampleStatus(r.status),
                    status_label=_label(r.status),
                    customer_id=r.customer_id,
                    customer_name=party.name if party else None,
                    requirement_id=r.requirement_id,
                    requested_on=r.requested_on,
                    required_by=r.required_by,
                    purpose=r.purpose,
                    ship_to=r.ship_to,
                    notes=r.notes,
                    prepared_on=r.prepared_on,
                    courier_name=r.courier_name,
                    tracking_number=r.tracking_number,
                    dispatched_on=r.dispatched_on,
                    feedback_due_on=r.feedback_due_on,
                    feedback_outcome=SampleFeedback(r.feedback_outcome)
                    if r.feedback_outcome
                    else None,
                    feedback_notes=r.feedback_notes,
                    feedback_on=r.feedback_on,
                    quotation_id=r.quotation_id,
                    quotation_ref=quotes.get(r.quotation_id) if r.quotation_id else None,
                    status_reason=r.status_reason,
                    lines=[SampleLineRead.model_validate(ln) for ln in lines.get(r.id, [])],
                    costs_visible=visible,
                    cost_currency=r.cost_currency if visible else None,
                    goods_cost=r.goods_cost if visible else None,
                    courier_cost=r.courier_cost if visible else None,
                    total_cost=total if visible else None,
                    archived_at=r.archived_at,
                    created_at=r.created_at,
                    updated_at=r.updated_at,
                    version=r.version,
                )
            )
        return out

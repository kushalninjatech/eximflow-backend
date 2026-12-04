"""Legalisation tracking (ADR 0361, DOC-15): jobs per shipment with ordered steps, dates and fees.

A job legalises some of a shipment's documents through a chain of steps (chamber of commerce, the
foreign ministry, an embassy...). Without steps in the request the chain comes from the buyer's
document rules (`party_document_requirements.legalisation`): **editable defaults**, because the
real chain differs by country pair and belongs to destination packs (E06/E07). Reads need
`trade:read`, writes `documents:write`.

Steps move `pending -> submitted -> done` (or `rejected`, with a reason); a step can't be submitted
before the one before it is done. The job's status is derived: `pending` (nothing submitted),
`in_progress`, `done` (every step done) or `blocked` (a step was rejected). Fees add up into
`fees_total` while they share one currency.

Every write bumps the job's version (the `ETag`), records an audit entry and a domain event, and
re-arms the reminder: a timer 3 days before `needed_by` that raises one task on the shipment while
the job isn't done (`handle_legalisation_needed_by`).
"""

from __future__ import annotations

import builtins
import uuid
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import UTC, date, datetime, time, timedelta
from decimal import Decimal
from typing import TYPE_CHECKING, Any

from app.core import clock, copy
from app.core.constants import ActorType, AuditAction, TimerStatus
from app.core.diff import changes_between
from app.core.exceptions import BadRequestError, ConflictError, NotFoundError, UnprocessableError
from app.core.http import ensure_version
from app.core.legalisation_constants import (
    DEFAULT_CHAINS,
    LEGALISATION_SUBJECT,
    LEGALISATION_TIMER,
    REMINDER_DAYS,
    STEP_TRANSITIONS,
    JobStatus,
    LegalisationStep,
    StepStatus,
    timer_key,
)
from app.core.logging import get_logger
from app.core.shipment_constants import TaskSource
from app.core.tenancy import TenantContext
from app.models.document import Document
from app.models.legalisation import LegalisationJob, LegalisationStepRow
from app.models.shipment import Shipment
from app.repositories.activity import AuditRepository, EventRepository
from app.repositories.legalisation import LegalisationRepository, LinkedDocument
from app.repositories.party_document_requirement import PartyDocumentRequirementRepository
from app.repositories.reliability import TimerRepository
from app.repositories.shipment import ShipmentRepository
from app.repositories.shipment_requirement import ShipmentDocRequirementRepository
from app.schemas.approval import MoneyRead
from app.schemas.legalisation import (
    LegalisationCreate,
    LegalisationDocumentRead,
    LegalisationJobRead,
    LegalisationStepIn,
    LegalisationStepRead,
    LegalisationStepUpdate,
    LegalisationUpdate,
)
from app.schemas.shipment import TaskCreate
from app.services.payments.money import fits_minor_unit, round_money
from app.validators.iso import validate_currency

if TYPE_CHECKING:
    from app.repositories.unit_of_work import UnitOfWork
    from app.services.timer_handlers import TimerHandlerRegistry, TimerJob

log = get_logger("legalisation")

SUBJECT = LEGALISATION_SUBJECT
_JOB_AUDITED = ("destination_country", "needed_by", "note")
_STEP_AUDITED = (
    "kind",
    "authority_name",
    "status",
    "submitted_on",
    "done_on",
    "reference",
    "fee_amount",
    "fee_currency",
    "reason",
)


# ================================================================ the rules (pure)


def default_chain(
    document_type_codes: Sequence[str],
    rules: dict[str, str | None],
    pack_chain: Sequence[LegalisationStep] = (),
) -> builtins.list[LegalisationStep]:
    """The default steps for these documents. A destination pack's chain (E06/E07) wins when it is
    not empty; otherwise each document's buyer rule gives a chain, and the chains are merged in
    document order without repeating a step kind. Empty when no document has a rule that asks
    for legalisation."""
    if pack_chain:
        return list(dict.fromkeys(pack_chain))
    out: list[LegalisationStep] = []
    for code in document_type_codes:
        for kind in DEFAULT_CHAINS.get(rules.get(code) or "", ()):
            if kind not in out:
                out.append(kind)
    return out


def job_status(statuses: Sequence[str]) -> JobStatus:
    if any(s == StepStatus.REJECTED for s in statuses):
        return JobStatus.BLOCKED
    if statuses and all(s == StepStatus.DONE for s in statuses):
        return JobStatus.DONE
    if all(s == StepStatus.PENDING for s in statuses):
        return JobStatus.PENDING
    return JobStatus.IN_PROGRESS


def fees_total(steps: Sequence[LegalisationStepRow]) -> tuple[Decimal, str] | None:
    """The fees summed when they share one currency; None when there are none or they differ."""
    fees = [(s.fee_amount, s.fee_currency) for s in steps if s.fee_amount is not None]
    currencies = {c for _, c in fees}
    if not fees or len(currencies) != 1:
        return None
    (currency,) = currencies
    assert currency is not None
    return sum((a for a, _ in fees if a is not None), Decimal(0)), currency


def reminder_due(needed_by: date, today: date, now: datetime) -> datetime | None:
    """When the reminder fires: the start of the day `REMINDER_DAYS` before `needed_by`, or now
    when that day has passed but the job is not yet late. None once `needed_by` is behind us."""
    if needed_by < today:
        return None
    start = datetime.combine(needed_by - timedelta(days=REMINDER_DAYS), time(0), tzinfo=UTC)
    return max(start, now)


def _unprocessable(key: str, code: str | None = None, **details: Any) -> UnprocessableError:
    return UnprocessableError(copy.LEGALISATION[key], details={"code": code or key, **details})


# ================================================================ the service


@dataclass(frozen=True)
class LegalisationRepositories:
    jobs: LegalisationRepository
    shipments: ShipmentRepository
    rules: PartyDocumentRequirementRepository
    timers: TimerRepository
    requirements: ShipmentDocRequirementRepository
    audit: AuditRepository
    events: EventRepository


class LegalisationService:
    def __init__(self, ctx: TenantContext, repos: LegalisationRepositories) -> None:
        self._ctx = ctx
        self._r = repos

    # ---------------------------------------------------------------- reads

    async def list(self, shipment_id: uuid.UUID) -> builtins.list[LegalisationJobRead]:
        await self._shipment(shipment_id)
        return await self._reads(await self._r.jobs.live_for_shipment(shipment_id))

    # ---------------------------------------------------------------- writes

    async def create(self, shipment_id: uuid.UUID, body: LegalisationCreate) -> LegalisationJobRead:
        shipment = await self._shipment(shipment_id)
        documents = await self._documents(shipment_id, body.document_ids)
        if body.steps is not None:
            chain = [
                LegalisationStepIn(kind=s.kind, authority_name=s.authority_name) for s in body.steps
            ]
        else:
            rules = {
                r.document_type_code: r.legalisation
                for r in await self._r.rules.live_for_party(shipment.customer_id)
            }
            kinds = default_chain([d.document_type_code for d in documents], rules)
            if not kinds:
                raise _unprocessable("steps_required", "legalisation_steps_required")
            chain = [LegalisationStepIn(kind=k) for k in kinds]
        job = await self._r.jobs.add(
            LegalisationJob(
                tenant_id=self._ctx.tenant_id,
                shipment_id=shipment.id,
                destination_country=body.destination_country or shipment.destination_country,
                needed_by=body.needed_by,
                note=body.note or None,
                version=1,
                created_by=self._ctx.actor_id,
                updated_by=self._ctx.actor_id,
            )
        )
        await self._r.jobs.add_steps(self._steps(job, chain))
        await self._r.jobs.replace_documents(self._ctx.tenant_id, job.id, [d.id for d in documents])
        await self._r.jobs.refresh(job)
        await self._sync_timer(job)
        await self._sync_requirements(shipment.id)
        await self._r.audit.record(
            self._ctx,
            action=AuditAction.CREATE,
            subject_type=SUBJECT,
            subject_id=job.id,
            summary=f"Legalisation for {shipment.ref}: {len(chain)} steps",
        )
        await self._event(
            job, "legalisation.created", shipment, steps=len(chain), documents=len(documents)
        )
        return (await self._reads([job]))[0]

    async def update(
        self,
        shipment_id: uuid.UUID,
        job_id: uuid.UUID,
        body: LegalisationUpdate,
        *,
        expected_version: int,
    ) -> LegalisationJobRead:
        shipment = await self._shipment(shipment_id)
        job = await self._locked(shipment_id, job_id)
        steps = (await self._r.jobs.steps_for([job.id]))[job.id]
        sent = body.model_fields_set
        # State before version: repeating a stale replace still gets the meaningful error.
        if "steps" in sent and any(s.status != StepStatus.PENDING for s in steps):
            raise _unprocessable("steps_locked")
        ensure_version(expected_version, job.version)
        before = {f: self._jsonable(getattr(job, f)) for f in _JOB_AUDITED}
        if "needed_by" in sent:
            job.needed_by = body.needed_by
        if "note" in sent:
            job.note = body.note or None
        diff = changes_between(before, {f: self._jsonable(getattr(job, f)) for f in _JOB_AUDITED})
        if "document_ids" in sent and body.document_ids is not None:
            documents = await self._documents(shipment_id, body.document_ids)
            current = {
                d.document_id for d in (await self._r.jobs.linked_documents([job.id]))[job.id]
            }
            if current != {d.id for d in documents}:
                await self._r.jobs.replace_documents(
                    self._ctx.tenant_id, job.id, [d.id for d in documents]
                )
                diff["documents"] = {
                    "from": sorted(str(i) for i in current),
                    "to": sorted(str(d.id) for d in documents),
                }
        if "steps" in sent and body.steps is not None:
            old_kinds = [s.kind for s in steps]
            new_kinds = [s.kind.value for s in body.steps]
            # Same chain: keep the rows, so step ids stay valid under the unchanged ETag.
            if old_kinds != new_kinds or [s.authority_name for s in steps] != [
                s.authority_name for s in body.steps
            ]:
                await self._r.jobs.delete_steps(job.id)
                await self._r.jobs.add_steps(self._steps(job, body.steps))
                diff["steps"] = {"from": old_kinds, "to": new_kinds}
        if not diff:
            return (await self._reads([job]))[0]
        await self._touch(job)
        await self._sync_timer(job)
        await self._sync_requirements(shipment.id)
        await self._r.audit.record(
            self._ctx,
            action=AuditAction.UPDATE,
            subject_type=SUBJECT,
            subject_id=job.id,
            summary=f"Legalisation for {shipment.ref} changed",
            changes=diff,
        )
        await self._event(job, "legalisation.updated", shipment, changed=sorted(diff))
        return (await self._reads([job]))[0]

    async def update_step(
        self,
        shipment_id: uuid.UUID,
        job_id: uuid.UUID,
        step_id: uuid.UUID,
        body: LegalisationStepUpdate,
        *,
        expected_version: int,
    ) -> LegalisationJobRead:
        shipment = await self._shipment(shipment_id)
        job = await self._locked(shipment_id, job_id)
        steps = (await self._r.jobs.steps_for([job.id]))[job.id]
        step = next((s for s in steps if s.id == step_id), None)
        if step is None:
            raise NotFoundError(
                copy.LEGALISATION["step_not_found"], details={"code": "step_not_found"}
            )
        sent = body.model_fields_set
        target = StepStatus(step.status) if body.status is None else body.status
        # State before version, like every write.
        if target != step.status:
            self._check_transition(steps, step, target)
        reason = self._reason(step, target, body)
        ensure_version(expected_version, job.version)

        before = {f: self._jsonable(getattr(step, f)) for f in _STEP_AUDITED}
        old_status = job_status([s.status for s in steps])
        today = clock.now().date()
        was = step.status
        step.status = target.value
        if "authority_name" in sent:
            step.authority_name = body.authority_name
        if "reference" in sent:
            step.reference = body.reference
        if "submitted_on" in sent:
            step.submitted_on = body.submitted_on
        if "done_on" in sent:
            step.done_on = body.done_on
        if target != was:
            self._apply_dates(step, was, target, sent, today)
        step.reason = reason
        if "fee" in sent:
            self._set_fee(step, body)
        self._check_dates(step)

        diff = changes_between(before, {f: self._jsonable(getattr(step, f)) for f in _STEP_AUDITED})
        if not diff:
            return (await self._reads([job]))[0]
        await self._r.jobs.flush()
        await self._touch(job)
        new_status = job_status([s.status for s in steps])
        await self._sync_timer(job)
        await self._sync_requirements(shipment.id)
        await self._r.audit.record(
            self._ctx,
            action=AuditAction.UPDATE,
            subject_type=SUBJECT,
            subject_id=job.id,
            summary=f"Legalisation step {step.position} of {shipment.ref} updated",
            changes={f"step_{step.position}.{k}": v for k, v in diff.items()},
        )
        await self._event(
            job,
            "legalisation.step_updated",
            shipment,
            step_id=str(step.id),
            position=step.position,
            kind=step.kind,
            step_status=step.status,
        )
        if new_status != old_status:
            await self._event(
                job,
                "legalisation.status_changed",
                shipment,
                from_status=old_status.value,
                to_status=new_status.value,
            )
        return (await self._reads([job]))[0]

    async def archive(
        self, shipment_id: uuid.UUID, job_id: uuid.UUID, *, expected_version: int
    ) -> None:
        shipment = await self._shipment(shipment_id)
        job = await self._locked(shipment_id, job_id)
        ensure_version(expected_version, job.version)
        job.archived_at = clock.now()
        await self._touch(job)
        await self._r.timers.cancel_for_subject(SUBJECT, job.id)
        await self._sync_requirements(shipment.id)
        await self._r.audit.record(
            self._ctx,
            action=AuditAction.ARCHIVE,
            subject_type=SUBJECT,
            subject_id=job.id,
            summary=f"Legalisation for {shipment.ref} archived",
        )
        await self._event(job, "legalisation.archived", shipment)

    # ---------------------------------------------------------------- steps

    def _steps(
        self, job: LegalisationJob, chain: Sequence[LegalisationStepIn]
    ) -> builtins.list[LegalisationStepRow]:
        return [
            LegalisationStepRow(
                tenant_id=self._ctx.tenant_id,
                job_id=job.id,
                position=n,
                kind=s.kind.value,
                authority_name=s.authority_name,
                status=StepStatus.PENDING.value,
            )
            for n, s in enumerate(chain, start=1)
        ]

    @staticmethod
    def _check_transition(
        steps: Sequence[LegalisationStepRow], step: LegalisationStepRow, target: StepStatus
    ) -> None:
        current = StepStatus(step.status)
        if target not in STEP_TRANSITIONS[current]:
            raise UnprocessableError(
                copy.LEGALISATION["step_transition_invalid"].format(
                    to=target.value, current=current.value
                ),
                details={
                    "code": "step_transition_invalid",
                    "from": current.value,
                    "to": target.value,
                },
            )
        before = next((s for s in steps if s.position == step.position - 1), None)
        after = next((s for s in steps if s.position == step.position + 1), None)
        if (
            target == StepStatus.SUBMITTED
            and before is not None
            and before.status != StepStatus.DONE
        ):
            raise _unprocessable("step_out_of_order", "step_transition_invalid", to=target.value)
        if current == StepStatus.DONE and after is not None and after.status != StepStatus.PENDING:
            raise _unprocessable("step_reopen_blocked", "step_transition_invalid", to=target.value)

    @staticmethod
    def _reason(
        step: LegalisationStepRow, target: StepStatus, body: LegalisationStepUpdate
    ) -> str | None:
        """The reason is kept only while the step is rejected, and a rejection needs one."""
        if target != StepStatus.REJECTED:
            return None
        text = body.reason if "reason" in body.model_fields_set else step.reason
        text = (text or "").strip()
        if not text:
            raise _unprocessable("reason_required")
        return text

    @staticmethod
    def _apply_dates(
        step: LegalisationStepRow,
        was: str,
        target: StepStatus,
        sent: set[str],
        today: date,
    ) -> None:
        """Dates follow a status move unless the person gave them: a submission is dated today
        (a reopened step keeps its date), a finish is dated today, anything else has no finish."""
        if target == StepStatus.PENDING:
            step.submitted_on = step.done_on = None
            return
        if target == StepStatus.SUBMITTED and "submitted_on" not in sent:
            step.submitted_on = step.submitted_on if was == StepStatus.DONE else today
        if target == StepStatus.DONE:
            if "done_on" not in sent:
                step.done_on = today
        elif "done_on" not in sent:
            step.done_on = None

    @staticmethod
    def _check_dates(step: LegalisationStepRow) -> None:
        status = StepStatus(step.status)
        bad = (
            (status == StepStatus.PENDING and (step.submitted_on or step.done_on))
            or (status in (StepStatus.SUBMITTED, StepStatus.REJECTED) and step.done_on)
            or (status == StepStatus.DONE and (step.submitted_on is None or step.done_on is None))
            or (
                step.submitted_on is not None
                and step.done_on is not None
                and step.done_on < step.submitted_on
            )
        )
        if bad:
            raise _unprocessable("step_dates_invalid")

    @staticmethod
    def _set_fee(step: LegalisationStepRow, body: LegalisationStepUpdate) -> None:
        if body.fee is None:
            step.fee_amount = step.fee_currency = None
            return
        if not validate_currency(body.fee.currency, tradable=True).ok:
            raise _unprocessable("currency_unknown", "legalisation_currency")
        if not fits_minor_unit(body.fee.amount, body.fee.currency):
            raise _unprocessable("fee_precision", "legalisation_fee")
        step.fee_amount = round_money(body.fee.amount, body.fee.currency)
        step.fee_currency = body.fee.currency

    # ---------------------------------------------------------------- lookups

    async def _shipment(self, shipment_id: uuid.UUID) -> Shipment:
        shipment = await self._r.shipments.get_live(shipment_id)
        if shipment is None:
            raise NotFoundError(
                copy.LEGALISATION["shipment_not_found"], details={"code": "shipment_not_found"}
            )
        return shipment

    async def _locked(self, shipment_id: uuid.UUID, job_id: uuid.UUID) -> LegalisationJob:
        job = await self._r.jobs.get_for_shipment(shipment_id, job_id, lock=True)
        if job is None:
            raise NotFoundError(copy.LEGALISATION["not_found"], details={"code": "not_found"})
        return job

    async def _documents(
        self, shipment_id: uuid.UUID, ids: Sequence[uuid.UUID]
    ) -> builtins.list[Document]:
        """The documents, in the order given; one that isn't a live document of this shipment is
        422 `legalisation_document_foreign`."""
        wanted = list(dict.fromkeys(ids))
        found = {d.id: d for d in await self._r.jobs.documents_of_shipment(shipment_id, wanted)}
        missing = [str(i) for i in wanted if i not in found]
        if missing:
            raise _unprocessable(
                "document_foreign", "legalisation_document_foreign", document_ids=missing
            )
        return [found[i] for i in wanted]

    # ---------------------------------------------------------------- bookkeeping

    async def _touch(self, job: LegalisationJob) -> None:
        job.version += 1
        job.updated_by = self._ctx.actor_id
        await self._r.jobs.flush()
        await self._r.jobs.refresh(job)

    async def _sync_requirements(self, shipment_id: uuid.UUID) -> None:
        """Mark the shipment's requirement rows `legalised` in their buyer instructions while a
        live, done job covers that document type (append-only hook, ADR 0361 section 10)."""
        jobs = await self._r.jobs.live_for_shipment(shipment_id)
        steps = await self._r.jobs.steps_for([j.id for j in jobs])
        linked = await self._r.jobs.linked_documents([j.id for j in jobs])
        covered = {
            d.document_type_code
            for j in jobs
            if job_status([s.status for s in steps[j.id]]) == JobStatus.DONE
            for d in linked[j.id]
        }
        for row in await self._r.requirements.for_shipment(shipment_id):
            current = row.buyer_instructions
            if current is None or bool(current.get("legalised")) == (
                row.document_type_code in covered
            ):
                continue
            row.buyer_instructions = {**current, "legalised": row.document_type_code in covered}
        await self._r.jobs.flush()

    async def _sync_timer(self, job: LegalisationJob) -> None:
        """One reminder per job and needed-by date; a moved date or a finished job cancels the
        old one."""
        steps = (await self._r.jobs.steps_for([job.id]))[job.id]
        current = job_status([s.status for s in steps])
        now = clock.now()
        due = (
            None
            if job.needed_by is None or job.archived_at is not None or current == JobStatus.DONE
            else reminder_due(job.needed_by, now.date(), now)
        )
        key = timer_key(job.id, job.needed_by.isoformat()) if due and job.needed_by else None
        for timer in await self._r.timers.pending_for_subject(SUBJECT, job.id):
            if timer.kind == LEGALISATION_TIMER and timer.dedupe_key != key:
                timer.status = TimerStatus.CANCELLED.value
        await self._r.timers.flush()
        if due is None or key is None or job.needed_by is None:
            return
        await self._r.timers.schedule(
            tenant_id=job.tenant_id,
            kind=LEGALISATION_TIMER,
            subject_type=SUBJECT,
            subject_id=job.id,
            due_at=due,
            payload={"needed_by": job.needed_by.isoformat(), "shipment_id": str(job.shipment_id)},
            dedupe_key=key,
            rearm=True,
        )

    async def _event(
        self, job: LegalisationJob, type_: str, shipment: Shipment, **extra: Any
    ) -> None:
        # No fees in events: the activity feed is workspace-wide (ADR 0025 §5).
        await self._r.events.append(
            self._ctx,
            type=type_,
            subject_type=SUBJECT,
            subject_id=job.id,
            payload={
                "label": copy.LEGALISATION_EVENTS[type_],
                "shipment_id": str(shipment.id),
                "ref": shipment.ref,
                **extra,
            },
        )

    @staticmethod
    def _jsonable(value: object) -> object:
        if isinstance(value, (date, datetime, Decimal)):
            return str(value) if not isinstance(value, Decimal) else format(value, "f")
        return value

    # ---------------------------------------------------------------- read model

    async def _reads(self, jobs: Sequence[LegalisationJob]) -> builtins.list[LegalisationJobRead]:
        ids = [j.id for j in jobs]
        steps = await self._r.jobs.steps_for(ids)
        docs = await self._r.jobs.linked_documents(ids)
        return [self._read(j, steps[j.id], docs[j.id]) for j in jobs]

    @staticmethod
    def _read(
        job: LegalisationJob,
        steps: Sequence[LegalisationStepRow],
        documents: Sequence[LinkedDocument],
    ) -> LegalisationJobRead:
        total = fees_total(steps)
        return LegalisationJobRead(
            id=job.id,
            shipment_id=job.shipment_id,
            destination_country=job.destination_country,
            needed_by=job.needed_by,
            status=job_status([s.status for s in steps]),
            documents=[
                LegalisationDocumentRead(
                    document_id=d.document_id,
                    document_type_code=d.document_type_code,
                    doc_number=d.doc_number,
                )
                for d in documents
            ],
            steps=[
                LegalisationStepRead(
                    id=s.id,
                    position=s.position,
                    kind=LegalisationStep(s.kind),
                    authority_name=s.authority_name,
                    status=StepStatus(s.status),
                    submitted_on=s.submitted_on,
                    done_on=s.done_on,
                    reference=s.reference,
                    fee=None
                    if s.fee_amount is None or s.fee_currency is None
                    else MoneyRead(amount=s.fee_amount, currency=s.fee_currency),
                    reason=s.reason,
                )
                for s in steps
            ],
            fees_total=None if total is None else MoneyRead(amount=total[0], currency=total[1]),
            note=job.note,
            version=job.version,
            created_at=job.created_at,
            updated_at=job.updated_at,
            archived_at=job.archived_at,
        )


# ================================================================ the reminder timer


async def handle_legalisation_needed_by(ctx: TenantContext, uow: UnitOfWork, job: TimerJob) -> None:
    """One task on the shipment, three days before the job is needed, while it isn't done.
    Idempotent: the task carries the timer's dedupe key. A stale reminder (the job is done,
    archived or its date moved) does nothing."""
    from app.services.shipments.coordinator import ShipmentCoordinator
    from app.services.shipments.proposals import TaskAdded

    jobs = uow.repo(LegalisationRepository)
    row = await jobs.get(job.subject_id)
    expected = str(job.payload.get("needed_by", ""))
    if (
        row is None
        or row.archived_at is not None
        or row.needed_by is None
        or row.needed_by.isoformat() != expected
    ):
        log.info("legalisation_reminder_stale", timer_id=str(job.id))
        return
    steps = (await jobs.steps_for([row.id]))[row.id]
    if job_status([s.status for s in steps]) == JobStatus.DONE:
        return
    shipment = await uow.shipments.shipments.get_live(row.shipment_id)
    if shipment is None:
        log.info("legalisation_reminder_shipment_gone", timer_id=str(job.id))
        return
    key = job.dedupe_key or timer_key(row.id, expected)
    open_steps = sum(1 for s in steps if s.status != StepStatus.DONE)
    when = row.needed_by.strftime("%d %b %Y")
    base: dict[str, Any] = {
        "title": copy.LEGALISATION["reminder_task"].format(ref=shipment.ref, date=when),
        "detail": copy.LEGALISATION["reminder_detail"].format(open=open_steps, total=len(steps)),
        "due_at": datetime.combine(row.needed_by, time(0), tzinfo=UTC),
        "subject_type": "shipment",
        "subject_id": shipment.id,
    }
    coordinator = ShipmentCoordinator(ctx, uow.shipments)

    async def add(assignee: uuid.UUID | None) -> uuid.UUID | None:
        proposal = TaskAdded(
            task=TaskCreate.model_validate({**base, "assignee_user_id": assignee}),
            source=TaskSource.TIMER,
            dedupe_key=key,
        )
        result = await coordinator.apply(shipment.id, proposal)
        return result.subject_id if result.changed else None

    try:
        try:
            task_id = await add(shipment.owner_user_id)
        except BadRequestError:
            # The owner left the workspace: leave the task unassigned rather than lose it.
            task_id = await add(None)
    except (NotFoundError, ConflictError):
        log.info("legalisation_reminder_shipment_closed", timer_id=str(job.id))
        return
    if task_id is None:
        return
    await uow.events.append(
        ctx,
        type="legalisation.reminder",
        subject_type=SUBJECT,
        subject_id=row.id,
        payload={
            "label": copy.LEGALISATION_EVENTS["legalisation.reminder"],
            "shipment_id": str(shipment.id),
            "ref": shipment.ref,
            "needed_by": expected,
            "task_id": str(task_id),
            "actor": ActorType.SYSTEM.value,
        },
    )


def register_legalisation_timers(registry: TimerHandlerRegistry) -> None:
    registry.register(LEGALISATION_TIMER, handle_legalisation_needed_by)

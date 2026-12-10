"""Proof-of-export evidence tasks from an invoice's tax treatment (#69, GLOBAL_PLAN §5.4).

When an invoice is issued under a treatment whose pack fact names the evidence that keeps it
(`TaxTreatment.evidence`: the documents, the deadline and what happens without them), a task
"Collect proof of export for {ref}" opens on the invoice, due by the pack's evidence deadline.
It closes itself once every required document is on the invoice's shipment. This is the manual
twin of keeping the zero rate: a person collects the papers; nothing here files or decides tax.

Pure parts first (when the period starts, the due date, the task's text, "is everything on
file?"), then `EvidenceTaskService`, which reads the records and writes the task, then the
domain-event hooks (ADR 0076) that call it: an invoice issued, a customs declaration's exit (to
fill a due date that waited for the export date) and a document added to the shipment.

Every write is idempotent: one task per invoice (its dedupe key), a due date set once, a task
closed once. Reopening when a document is archived is out of scope.
"""

from __future__ import annotations

import uuid
from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from datetime import UTC, date, datetime, time
from typing import Any, Final

from app.core import clock, copy
from app.core.constants import ActorType, AuditAction, TradeDirection
from app.core.customs_constants import CustomsDeclarationStatus
from app.core.diff import changes_between
from app.core.document_constants import DocumentStatus
from app.core.execution_constants import TransportDocumentStatus
from app.core.money_constants import AdvanceStatus
from app.core.payment_constants import InvoiceKind, InvoiceStatus
from app.core.record_constants import TaskPriority
from app.core.rules_constants import FactStatus
from app.core.shipment_constants import (
    OPEN_TASK_STATUSES,
    RequiredDocStatus,
    TaskAssigneeType,
    TaskSource,
    TaskStatus,
)
from app.core.subjects import SubjectType
from app.core.tenancy import TenantContext
from app.db.session import DbSession
from app.models.audit import DomainEvent
from app.models.customs import CustomsDeclaration
from app.models.payments import Invoice
from app.models.shipment_execution import TransportDocument
from app.models.shipment_requirement import ShipmentDocRequirement
from app.models.task import Task
from app.packs.facts import EvidenceRule, StartEvent, TaxTreatment
from app.repositories import event_hooks
from app.repositories.activity import AuditRepository, EventRepository
from app.repositories.customs import CustomsDeclarationRepository
from app.repositories.document import DocumentRepository, DocumentTypeRepository
from app.repositories.event_hooks import HookScope
from app.repositories.money import AdvanceRepository
from app.repositories.payments import InvoiceFilters, InvoiceRepository
from app.repositories.shipment import ShipmentRepository, TaskRepository
from app.repositories.shipment_execution import TransportDocumentRepository
from app.repositories.shipment_requirement import DocumentFact, ShipmentDocRequirementRepository
from app.services.calendars.business_days import CountryCalendar, calendar_for
from app.services.calendars.deadlines import due_date
from app.services.invoice_tax.selection import known_treatment
from app.services.invoice_tax.service import InvoiceTaxService
from app.services.record_support import jsonable

# What the task is about inside its record (`tasks.subject_type`), and its dedupe key.
EVIDENCE_SUBJECT: Final = "tax_evidence"
INVOICE: Final = SubjectType.INVOICE.value
TASK: Final = SubjectType.TASK.value

# Periods counted from the invoice itself. A time of supply is taken as the issue date. "The
# earlier of invoice or payment" counts from the first advance recorded for the invoice's order
# when that came first (`start_on`), and the task says an earlier payment moves the deadline.
_FROM_INVOICE: Final = frozenset(
    {StartEvent.ISSUE, StartEvent.INVOICE_DATE, StartEvent.TIME_OF_SUPPLY}
)
# Periods counted from a date customs records on the shipment: the task waits for it.
_FROM_CUSTOMS: Final = frozenset(
    {StartEvent.EXPORT, StartEvent.CUSTOMS_CLEARANCE, StartEvent.DECLARATION_ACCEPTANCE}
)
# A requirement row in one of these states has its document on the shipment.
_REQUIREMENT_ON_FILE: Final = frozenset({RequiredDocStatus.RECEIVED, RequiredDocStatus.APPROVED})
# A current document in one of these states is in hand: drafted, received (in review) or further.
# Not yet (not started, requested), refused (rejected), not needed, or flagged with a discrepancy
# does not count: a bill of lading that disagrees with the invoice proves nothing yet.
_DOCUMENT_ON_FILE: Final = frozenset(
    {
        DocumentStatus.DRAFT,
        DocumentStatus.IN_REVIEW,
        DocumentStatus.APPROVED,
        DocumentStatus.ISSUED,
        DocumentStatus.SUBMITTED,
        DocumentStatus.ACCEPTED,
    }
)
_TRANSPORT_ISSUED: Final = frozenset(
    {TransportDocumentStatus.ISSUED.value, TransportDocumentStatus.RELEASED.value}
)
_ISSUED_INVOICES: Final = tuple(
    s.value for s in InvoiceStatus if s not in (InvoiceStatus.DRAFT, InvoiceStatus.CANCELLED)
)
_AUDITED: Final = ("title", "detail", "assignee_user_id", "due_at", "status", "priority")


def dedupe_key(invoice_id: uuid.UUID) -> str:
    return f"{EVIDENCE_SUBJECT}:{invoice_id}"


# ================================================================ pure


@dataclass(frozen=True, slots=True)
class ShipmentDates:
    """The dates an evidence period can start from: the invoice's, and what customs and the
    carrier recorded for its shipment (None: not recorded yet)."""

    issue_date: date
    exited_on: date | None = None  # the export declaration's exit (IN: EGM)
    bl_date: date | None = None  # the transport document's on-board (else issue) date
    cleared_on: date | None = None
    declared_on: date | None = None
    paid_on: date | None = None  # the first advance recorded for the invoice's order

    @property
    def export_date(self) -> date | None:
        """The goods left: the declaration's exit, else the bill of lading's date."""
        return self.exited_on or self.bl_date


def start_on(start: StartEvent, dates: ShipmentDates) -> date | None:
    """The day an evidence period counts from, or None while it isn't known (or the pack's
    start isn't one an invoice task can count from)."""
    if start in _FROM_INVOICE:
        return dates.issue_date
    if start is StartEvent.EARLIER_OF_INVOICE_OR_PAYMENT:
        return min(dates.issue_date, dates.paid_on) if dates.paid_on else dates.issue_date
    if start is StartEvent.EXPORT:
        return dates.export_date
    if start is StartEvent.CUSTOMS_CLEARANCE:
        return dates.cleared_on or dates.export_date
    if start is StartEvent.DECLARATION_ACCEPTANCE:
        return dates.declared_on
    return None


def evidence_due(
    evidence: EvidenceRule, dates: ShipmentDates, calendar: CountryCalendar
) -> date | None:
    """When the evidence is due (None: no deadline, or its start isn't known yet)."""
    deadline = evidence.deadline
    if deadline is None:
        return None
    begins = start_on(deadline.start, dates)
    return due_date(deadline, begins, calendar) if begins is not None else None


def waits_for_customs(evidence: EvidenceRule, dates: ShipmentDates) -> bool:
    """The deadline counts from a customs date that isn't recorded yet."""
    deadline = evidence.deadline
    return (
        deadline is not None
        and deadline.start in _FROM_CUSTOMS
        and start_on(deadline.start, dates) is None
    )


def due_at(day: date | None) -> datetime | None:
    """A due day as the task's `due_at` (midnight UTC, as other dated tasks)."""
    return datetime.combine(day, time(0), tzinfo=UTC) if day is not None else None


@dataclass(frozen=True, slots=True)
class EvidencePlan:
    """What the task for one invoice says and when it is due."""

    treatment: TaxTreatment
    evidence: EvidenceRule
    verify_note: str | None  # the treatment's or rule's "to verify" note, when one is
    due: date | None
    pending: bool  # waiting for the export date
    starts: date | None = None  # the day the period counts from, when known


def verify_note(
    treatment: TaxTreatment, evidence: EvidenceRule, snapshot_status: str | None
) -> str | None:
    """The note to show when the treatment (as snapshotted at issue, else the pack's) or its
    evidence rule is still to verify; None when both are verified."""
    treatment_status = snapshot_status or treatment.status.value
    if evidence.status is FactStatus.TO_VERIFY:
        return evidence.provenance.verify or copy.EVIDENCE_TASKS["verify_unknown"]
    if treatment_status == FactStatus.TO_VERIFY.value:
        return treatment.provenance.verify or copy.EVIDENCE_TASKS["verify_unknown"]
    return None


def task_title(ref: str | None) -> str:
    return copy.EVIDENCE_TASKS["title"].format(ref=ref or "")[:300]


def _sentence(text: str) -> str:
    text = text.strip()
    return text if text.endswith((".", "!", "?")) else f"{text}."


def task_detail(plan: EvidencePlan, names: dict[str, str]) -> str:
    """Needed documents (name and code), the consequence, the day an "earlier of invoice or
    payment" period counts from, the to-verify note, and why there is no due date when there
    isn't one."""
    t = copy.EVIDENCE_TASKS

    def shown(code: str) -> str:
        name = names.get(code, code)
        return t["document"].format(name=name, code=code) if name != code else code

    parts: list[str] = []
    if plan.evidence.documents:
        documents = ", ".join(shown(code) for code in plan.evidence.documents)
        parts.append(t["needed"].format(documents=documents))
    if plan.evidence.any_of:
        options = "; or ".join(
            " + ".join(shown(code) for code in option) for option in plan.evidence.any_of
        )
        key = "one_of" if plan.evidence.documents else "one_of_only"
        parts.append(t[key].format(options=options))
    if plan.evidence.consequence:
        parts.append(t["consequence"].format(consequence=_sentence(plan.evidence.consequence)))
    deadline = plan.evidence.deadline
    if (
        deadline is not None
        and deadline.start is StartEvent.EARLIER_OF_INVOICE_OR_PAYMENT
        and plan.starts is not None
    ):
        parts.append(t["earlier_payment"].format(date=plan.starts.strftime("%d %b %Y")))
    if plan.verify_note:
        parts.append(t["to_verify"].format(note=plan.verify_note))
    if plan.due is None and deadline is not None:
        key = "pending" if plan.pending else "no_start"
        parts.append(t[key].format(rule=deadline.rule.rstrip(".")))
    return " ".join(parts)


def on_file(
    documents: Iterable[DocumentFact], requirements: Iterable[ShipmentDocRequirement]
) -> frozenset[str]:
    """Document type codes the shipment holds: a current document of that type in hand (drafted,
    received or further), or a requirement row received or approved (a reference recorded, a
    transport document recorded without a file). A type whose current documents are only flagged
    with a discrepancy is not held, even when its requirement row has not caught up yet."""
    docs = list(documents)
    in_hand = {d.document_type_code for d in docs if DocumentStatus(d.status) in _DOCUMENT_ON_FILE}
    flagged = {
        d.document_type_code for d in docs if DocumentStatus(d.status) is DocumentStatus.DISCREPANCY
    }
    held = {
        r.document_type_code
        for r in requirements
        if RequiredDocStatus(r.status) in _REQUIREMENT_ON_FILE
    }
    return frozenset((held - flagged) | in_hand)


def all_on_file(required: Sequence[str], held: frozenset[str]) -> bool:
    return bool(required) and all(code in held for code in required)


def shipment_dates(
    issue_date: date,
    declarations: Iterable[CustomsDeclaration],
    transport: Iterable[TransportDocument],
    *,
    paid_on: date | None = None,
) -> ShipmentDates:
    """The earliest export dates of the shipment's live export declarations and issued
    transport documents."""
    live = [
        d
        for d in declarations
        if d.status != CustomsDeclarationStatus.CANCELLED.value
        and d.trade_direction == TradeDirection.EXPORT.value
    ]
    bl_dates = [
        t.on_board_date or t.issue_date
        for t in transport
        if t.status in _TRANSPORT_ISSUED and (t.on_board_date or t.issue_date) is not None
    ]
    return ShipmentDates(
        issue_date=issue_date,
        exited_on=min((d.exited_on for d in live if d.exited_on), default=None),
        bl_date=min((d for d in bl_dates if d is not None), default=None),
        cleared_on=min((d.cleared_on for d in live if d.cleared_on), default=None),
        declared_on=min((d.declaration_date for d in live if d.declaration_date), default=None),
        paid_on=paid_on,
    )


# ================================================================ service


@dataclass(frozen=True)
class EvidenceRepositories:
    invoices: InvoiceRepository
    tasks: TaskRepository
    shipments: ShipmentRepository
    declarations: CustomsDeclarationRepository
    transport: TransportDocumentRepository
    requirements: ShipmentDocRequirementRepository
    documents: DocumentRepository
    document_types: DocumentTypeRepository
    advances: AdvanceRepository
    audit: AuditRepository
    events: EventRepository
    db: DbSession

    @classmethod
    def on(cls, db: DbSession) -> EvidenceRepositories:
        return cls(
            invoices=InvoiceRepository(db),
            tasks=TaskRepository(db),
            shipments=ShipmentRepository(db),
            declarations=CustomsDeclarationRepository(db),
            transport=TransportDocumentRepository(db),
            requirements=ShipmentDocRequirementRepository(db),
            documents=DocumentRepository(db),
            document_types=DocumentTypeRepository(db),
            advances=AdvanceRepository(db),
            audit=AuditRepository(db),
            events=EventRepository(db),
            db=db,
        )


def _snapshot(task: Task) -> dict[str, Any]:
    return {k: jsonable(getattr(task, k)) for k in _AUDITED}


class EvidenceTaskService:
    """Opens, dates and closes the proof-of-export task of an invoice. Writes are attributed to
    the system (the person whose change triggered it did not write the task)."""

    def __init__(self, ctx: TenantContext, repos: EvidenceRepositories) -> None:
        self._ctx = ctx
        self._system = ctx.model_copy(update={"actor_type": ActorType.SYSTEM, "actor_id": None})
        self._r = repos

    @classmethod
    def on(cls, ctx: TenantContext, db: DbSession) -> EvidenceTaskService:
        """On a caller's session (invoice finalise and the event hooks use it in their write)."""
        return cls(ctx, EvidenceRepositories.on(db))

    # ---------------------------------------------------------------- triggers

    async def on_issued(self, invoice_id: uuid.UUID) -> Task | None:
        """An invoice was issued: open its task (once), or bring the existing one up to date."""
        invoice = await self._r.invoices.get_one(invoice_id)
        if invoice is None or invoice.status not in _ISSUED_INVOICES:
            return None
        return await self.ensure(invoice)

    async def on_declaration(self, declaration_id: uuid.UUID) -> None:
        """Customs recorded something on a declaration (an exit fills a waiting due date)."""
        declaration = await self._r.declarations.get(declaration_id)
        if declaration is not None:
            await self.on_shipment(declaration.shipment_id)

    async def on_document(self, document_id: uuid.UUID) -> None:
        """A document was added, approved or linked: the shipment it is on may now hold all."""
        document = await self._r.documents.get_doc(document_id)
        if document is not None and document.shipment_id is not None:
            await self.on_shipment(document.shipment_id)

    async def on_shipment(self, shipment_id: uuid.UUID) -> None:
        """Refresh the open tasks of the shipment's issued invoices (never opens new ones)."""
        cursor: str | None = None
        while True:
            invoices, cursor = await self._r.invoices.search(
                InvoiceFilters(statuses=_ISSUED_INVOICES, shipment_id=shipment_id),
                cursor=cursor,
                limit=200,
            )
            for invoice in invoices:
                task = await self._r.tasks.get_by_dedupe_key(dedupe_key(invoice.id))
                if task is not None and self._open(task):
                    await self.ensure(invoice)
            if cursor is None:
                return

    # ---------------------------------------------------------------- the task

    async def plan(self, invoice: Invoice) -> EvidencePlan | None:
        """The evidence the invoice's treatment needs, or None (no treatment, or no rule). Only
        a commercial invoice is the supply's tax invoice: a proforma never opens a task."""
        if invoice.kind != InvoiceKind.COMMERCIAL.value:
            return None
        snapshot = invoice.tax_treatment or {}
        code = snapshot.get("code") or invoice.tax_treatment_code
        if not isinstance(code, str) or not code:
            return None
        taxes = InvoiceTaxService.on(self._ctx, self._r.db)
        seller = await taxes.seller(invoice)
        treatment = known_treatment(
            seller.pack,
            code,
            direction=TradeDirection(invoice.trade_direction),
            on=invoice.issue_date,
        )
        if treatment is None or treatment.evidence is None:
            return None
        evidence = treatment.evidence
        dates = await self._dates(invoice, evidence)
        calendar = _calendar(seller.country, evidence, dates)
        status = snapshot.get("status")
        return EvidencePlan(
            treatment=treatment,
            evidence=evidence,
            verify_note=verify_note(
                treatment, evidence, status if isinstance(status, str) else None
            ),
            due=evidence_due(evidence, dates, calendar),
            pending=waits_for_customs(evidence, dates),
            starts=start_on(evidence.deadline.start, dates) if evidence.deadline else None,
        )

    async def ensure(self, invoice: Invoice) -> Task | None:
        """Idempotent: the invoice's one task, created or refreshed (due date, closing)."""
        plan = await self.plan(invoice)
        if plan is None:
            return None
        task = await self._r.tasks.get_by_dedupe_key(dedupe_key(invoice.id))
        if task is None:
            # A concurrent first write loses on the unique dedupe key; the hooks run in a
            # savepoint, so only the task is undone, never the write that triggered it.
            task = await self._create(invoice, plan)
        else:
            task = await self._locked(task)
        if self._open(task) and task.due_at is None and plan.due is not None:
            await self._set_due(task, invoice, plan)
        if self._open(task):
            await self._close_if_complete(task, invoice, plan)
        return task

    async def _locked(self, task: Task) -> Task:
        """The task row locked for this write and read again: two triggers at once (two documents
        uploaded together) or a person's edit see each other's result instead of both closing
        it, or the system overwriting a cancel."""
        locked = await self._r.tasks.get_for_update(task.id) or task
        # FOR UPDATE waits for the other writer; the identity map would still hold the values
        # read before, so load the committed row.
        await self._r.tasks.refresh(locked)
        return locked

    @staticmethod
    def _open(task: Task) -> bool:
        return task.archived_at is None and TaskStatus(task.status) in OPEN_TASK_STATUSES

    async def _create(self, invoice: Invoice, plan: EvidencePlan) -> Task:
        owner = None
        if invoice.shipment_id is not None:
            shipment = await self._r.shipments.get(invoice.shipment_id)
            owner = shipment.owner_user_id if shipment is not None else None
        task = await self._r.tasks.add(
            Task(
                tenant_id=self._ctx.tenant_id,
                # The task lives on the invoice (its page and `GET /tasks` show it, ADR 0075).
                record_type=INVOICE,
                record_id=invoice.id,
                subject_type=EVIDENCE_SUBJECT,
                subject_id=invoice.id,
                title=task_title(invoice.ref),
                detail=task_detail(plan, await self._names(plan.evidence.codes)),
                assignee_type=TaskAssigneeType.HUMAN.value,
                assignee_user_id=owner,
                status=TaskStatus.OPEN.value,
                priority=TaskPriority.HIGH.value,
                due_at=due_at(plan.due),
                source=TaskSource.TIMER.value,
                dedupe_key=dedupe_key(invoice.id),
            )
        )
        await self._r.audit.record(
            self._system,
            action=AuditAction.CREATE,
            subject_type=TASK,
            subject_id=task.id,
            summary=copy.EVIDENCE_TASKS["created"].format(ref=invoice.ref)[:500],
            changes=changes_between({}, _snapshot(task)),
        )
        await self._event("task.created", task, fields=sorted(_AUDITED))
        return task

    async def _set_due(self, task: Task, invoice: Invoice, plan: EvidencePlan) -> None:
        before = _snapshot(task)
        task.due_at = due_at(plan.due)
        task.detail = task_detail(plan, await self._names(plan.evidence.codes))
        assert plan.due is not None
        await self._changed(
            task,
            before,
            copy.EVIDENCE_TASKS["due_set"].format(
                date=plan.due.strftime("%d %b %Y"), ref=invoice.ref
            ),
        )

    async def _close_if_complete(self, task: Task, invoice: Invoice, plan: EvidencePlan) -> None:
        if invoice.shipment_id is None:
            return
        held = on_file(
            await self._r.requirements.current_documents(invoice.shipment_id),
            await self._r.requirements.for_shipment(invoice.shipment_id),
        )
        if not plan.evidence.complete(held):
            return
        shipment = await self._r.shipments.get(invoice.shipment_id)
        before = _snapshot(task)
        task.status = TaskStatus.DONE.value
        task.completed_at = clock.now()
        task.remind_at = None
        # The system's note on the task's activity (comments need a person as their author).
        await self._changed(
            task,
            before,
            copy.EVIDENCE_TASKS["closed"].format(
                ref=invoice.ref, shipment=shipment.ref if shipment is not None else ""
            ),
        )

    async def _changed(self, task: Task, before: dict[str, Any], line: str) -> None:
        diff = changes_between(before, _snapshot(task))
        task.version += 1
        task.updated_by = None
        await self._r.tasks.flush()
        await self._r.audit.record(
            self._system,
            action=AuditAction.UPDATE,
            subject_type=TASK,
            subject_id=task.id,
            summary=line[:500],
            changes=diff,
        )
        await self._event("task.updated", task, fields=sorted(diff), line=line)

    async def _event(self, type_: str, task: Task, *, fields: Sequence[str], **extra: str) -> None:
        await self._r.events.append(
            self._system,
            type=type_,
            subject_type=TASK,
            subject_id=task.id,
            payload={
                "task_id": str(task.id),
                "title": task.title,
                "status": task.status,
                "assignee_user_id": str(task.assignee_user_id) if task.assignee_user_id else None,
                "record_type": task.record_type,
                "record_id": str(task.record_id),
                "fields": list(fields),
                "actor": ActorType.SYSTEM.value,
                **extra,
            },
        )

    # ---------------------------------------------------------------- reads

    async def _dates(self, invoice: Invoice, evidence: EvidenceRule) -> ShipmentDates:
        deadline = evidence.deadline
        paid_on = (
            await self._first_advance(invoice)
            if deadline is not None and deadline.start is StartEvent.EARLIER_OF_INVOICE_OR_PAYMENT
            else None
        )
        if invoice.shipment_id is None:
            return ShipmentDates(issue_date=invoice.issue_date, paid_on=paid_on)
        return shipment_dates(
            invoice.issue_date,
            await self._r.declarations.for_shipment(invoice.shipment_id),
            await self._r.transport.for_shipment(invoice.shipment_id),
            paid_on=paid_on,
        )

    async def _first_advance(self, invoice: Invoice) -> date | None:
        """The value date of the first advance held for the invoice's order (a payment before
        the invoice). Released advances went back to the receipt and don't count."""
        if invoice.sales_order_id is None:
            return None
        advances = await self._r.advances.for_order(invoice.sales_order_id)
        return min(
            (a.received_on for a in advances if a.status != AdvanceStatus.RELEASED.value),
            default=None,
        )

    async def _names(self, codes: Iterable[str]) -> dict[str, str]:
        """Display names: the product's document names, else the document type registry's."""
        names: dict[str, str] = {}
        for code in codes:
            name = copy.DOCUMENT_TYPES.get(code)
            if name is None:
                row = await self._r.document_types.get_by_code(code)
                name = row.name if row is not None else None
            if name:
                names[code] = name
        return names


def _calendar(country: str, evidence: EvidenceRule, dates: ShipmentDates) -> CountryCalendar:
    """The seller country's calendar in force when the period starts (workspace holiday
    overrides are not applied: #35 isn't on this branch)."""
    deadline = evidence.deadline
    begins = start_on(deadline.start, dates) if deadline is not None else None
    return calendar_for(country, begins or dates.issue_date)


# ================================================================ domain-event hooks

HOOK_ISSUED: Final = "invoice_tax.evidence.issued"
HOOK_EXPORT: Final = "invoice_tax.evidence.export"
HOOK_DOCUMENTS: Final = "invoice_tax.evidence.documents"
HOOK_SHIPMENT: Final = "invoice_tax.evidence.shipment"
ISSUED_EVENTS: Final = frozenset({"invoice.issued"})
EXPORT_EVENTS: Final = frozenset(
    {"customs_declaration.event_recorded", "customs_declaration.updated"}
)
DOCUMENT_EVENTS: Final = frozenset(
    {
        "document.uploaded",
        "document.version_added",
        "document.generated",
        "document.approved",
        "document.finalized",
        "document.issued",
        "document.updated",
        "document.drafted",
        "document.revised",
    }
)
# Shipment events (subject: the shipment) that can give the export date (a bill of lading's
# on-board date) or put a requirement on file without a document (a reference, a transport
# document recorded without a file).
SHIPMENT_EVENTS: Final = frozenset(
    {
        "shipment.reference_recorded",
        "shipment.transport_document_recorded",
        "shipment.transport_document_updated",
        "shipment.transport_document_draft_approved",
        "shipment.transport_document_issued",
        "shipment.transport_document_released",
    }
)


def _service(scope: HookScope, ctx: TenantContext) -> EvidenceTaskService:
    return EvidenceTaskService(ctx, scope.repo(EvidenceRepositories.on))


async def _on_issued(scope: HookScope, ctx: TenantContext, event: DomainEvent) -> None:
    if event.subject_id is not None:
        await _service(scope, ctx).on_issued(event.subject_id)


async def _on_export(scope: HookScope, ctx: TenantContext, event: DomainEvent) -> None:
    if event.subject_id is not None:
        await _service(scope, ctx).on_declaration(event.subject_id)


async def _on_document(scope: HookScope, ctx: TenantContext, event: DomainEvent) -> None:
    if event.subject_id is not None:
        await _service(scope, ctx).on_document(event.subject_id)


async def _on_shipment(scope: HookScope, ctx: TenantContext, event: DomainEvent) -> None:
    if event.subject_id is not None and event.subject_type == SubjectType.SHIPMENT.value:
        await _service(scope, ctx).on_shipment(event.subject_id)


def install() -> None:
    """Called at app and worker start-up (idempotent): one registration per trigger."""
    event_hooks.register(HOOK_ISSUED, ISSUED_EVENTS, _on_issued)
    event_hooks.register(HOOK_EXPORT, EXPORT_EVENTS, _on_export)
    event_hooks.register(HOOK_DOCUMENTS, DOCUMENT_EVENTS, _on_document)
    event_hooks.register(HOOK_SHIPMENT, SHIPMENT_EVENTS, _on_shipment)

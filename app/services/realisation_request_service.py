"""Extension, write-off and reduction requests for unrealised export proceeds (ADR 0375, RLS-05).

Finance raises a request against open export invoices of one currency (optionally naming their
realisation records), marks it sent, and records the bank's decision. Record only: nothing is
sent from here (the letter ticket adds the letter and its approval), so there is no approval and
no outbox item.

What a pack allows comes from its realisation scheme (`RealisationRequestRule`): a kind without a
rule is refused (409 `request_not_in_pack`); the rule's limits are advisory and only add warnings.

`draft` -> `sent` -> `approved` | `rejected`; `draft` | `sent` -> `withdrawn`. On approval:
- extension: the request keeps `extended_deadline`; each linked open realisation record gets the
  new deadline and a timeline entry (`RealisationService.apply_extension`);
- write-off / reduction: the approved amount is allocated over the invoices in order (oldest
  first), never more than each still owes, and booked as one internal credit note per invoice
  through the invoice-note service (ADR 0102). The notes are not sent to the buyer; the invoice's
  balance CHECK does the arithmetic. Realisation records are not touched, so e-BRC matching of
  what was received is unchanged.
"""

from __future__ import annotations

import builtins
import uuid
from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from datetime import date
from decimal import Decimal
from typing import Any, Protocol

from app.core import copy
from app.core.approval_constants import ActionType, ApprovalStatus, AutomationKey
from app.core.compose_constants import ComposeDocType, GeneratedStatus
from app.core.constants import AuditAction, Channel, PartyRole, TradeDirection
from app.core.diff import changes_between
from app.core.exceptions import ConflictError, NotFoundError, UnprocessableError
from app.core.http import ensure_version
from app.core.ids import new_id
from app.core.payment_constants import (
    OPEN_INVOICE_STATUSES,
    InvoiceNoteKind,
    InvoiceStatus,
    RealisationStatus,
)
from app.core.tenancy import TenantContext
from app.models.payments import Invoice, RealisationRecord
from app.models.realisation_request import (
    RealisationRequest,
    RealisationRequestInvoice,
    RealisationRequestLink,
)
from app.models.tenant import Tenant
from app.packs.base import (
    CountryPack,
    RealisationRequestKind,
    RealisationRequestRule,
    RequestFacts,
    RequestFinding,
    RequestInvoice,
    check_request,
    request_rule,
)
from app.packs.registry import get_pack
from app.repositories.activity import AuditRepository, EventRepository
from app.repositories.approval import ApprovalRepository
from app.repositories.compose import GeneratedDocumentRepository
from app.repositories.identity import TenantRepository
from app.repositories.party import PartyRepository
from app.repositories.realisation_request import RealisationRequestRepository
from app.schemas.approval import ProposalCreate, ProposalOutcome, Reasoning
from app.schemas.compose import GeneratedDocumentRead, GenerateRequest
from app.schemas.pagination import Page
from app.schemas.payments import InvoiceNoteCreate
from app.schemas.realisation_request import (
    LIVE_REQUEST_STATUSES,
    REQUEST_TRANSITIONS,
    RealisationRequestCreate,
    RealisationRequestRead,
    RealisationRequestSend,
    RealisationRequestStatus,
    RealisationRequestUpdate,
    RequestInvoiceRead,
    RequestWarningRead,
)
from app.services.invoice_lifecycle_service import InvoiceLifecycleService
from app.services.numbering_service import NumberingService
from app.services.payments.money import digits, fits_minor_unit, fmt, round_money
from app.services.payments_support import add_months, pack_for, tenant_today
from app.services.realisation_service import RealisationService

SUBJECT = "realisation_request"
SERIES = "realisation_request"
Status = RealisationRequestStatus
# An approval that will be (or is being) delivered: a second send is refused (#291).
_ON_ITS_WAY = frozenset({ApprovalStatus.APPROVED.value, ApprovalStatus.EDITED_AND_APPROVED.value})
Kind = RealisationRequestKind
DECIDED = frozenset({Status.APPROVED, Status.REJECTED})
_AUDITED = (
    "status",
    "reason",
    "requested_date",
    "extended_deadline",
    "amount",
    "bank_reference",
    "decided_on",
    "decision_note",
)


def _text(key: str, **params: object) -> str:
    return copy.REALISATION_REQUESTS[key].format(**params)


def _unprocessable(key: str, **params: object) -> UnprocessableError:
    return UnprocessableError(_text(key, **params), details={"code": key})


def _conflict(key: str, details: dict[str, Any] | None = None, **params: object) -> ConflictError:
    return ConflictError(_text(key, **params), details={"code": key, **(details or {})})


def _kind_label(kind: str) -> str:
    return copy.REALISATION_REQUEST_KIND_LABELS[kind]


def _status_label(status: str) -> str:
    return copy.REALISATION_REQUEST_STATUS_LABELS[status]


def _snapshot(r: RealisationRequest) -> dict[str, Any]:
    out: dict[str, Any] = {}
    for name in _AUDITED:
        value = getattr(r, name)
        if isinstance(value, Decimal):
            value = f"{value.normalize():f}"
        elif value is not None and not isinstance(value, str):
            value = str(value)
        out[name] = value
    return out


def _unique(ids: Iterable[uuid.UUID]) -> builtins.list[uuid.UUID]:
    return list(dict.fromkeys(ids))


def _invoice_order(invoice: Invoice) -> tuple[date, str, str]:
    """Allocation order: oldest invoice first, then by number."""
    return (invoice.issue_date, invoice.ref or "", str(invoice.id))


def allocate(amount: Decimal, capacities: Sequence[Decimal]) -> builtins.list[Decimal]:
    """Spread `amount` over the invoices in order, never more than each one's capacity (what it
    still owes). The caller has checked that the capacities cover the amount."""
    left = amount
    out: builtins.list[Decimal] = []
    for capacity in capacities:
        share = min(left, max(capacity, Decimal(0)))
        out.append(share)
        left -= share
    return out


def _warning(finding: RequestFinding) -> dict[str, Any]:
    limit = finding.limit
    value = format(limit.value.normalize(), "f")
    actual = format(finding.actual, "f") if finding.actual is not None else None
    message = _text(
        finding.code, label=limit.label, actual=actual or "", value=value, unit=limit.unit
    )
    if finding.invoice_ref:
        message = f"{finding.invoice_ref}: {message}"
    return {
        "code": finding.code,
        "message": message,
        "limit": limit.key,
        "label": limit.label,
        "measure": limit.measure.value,
        "limit_value": value,
        "unit": limit.unit,
        "actual": actual,
        "invoice_ref": finding.invoice_ref,
        "sources": list(limit.sources),
        "accessed_on": limit.accessed_on.isoformat() if limit.accessed_on else None,
        "verified": limit.verified,
    }


def _base_total(invoice: Invoice) -> Decimal | None:
    if invoice.booked_fx_rate is None or invoice.booked_base_currency is None:
        return None
    return round_money(invoice.total_amount * invoice.booked_fx_rate, invoice.booked_base_currency)


@dataclass(frozen=True)
class RealisationRequestRepositories:
    requests: RealisationRequestRepository
    tenants: TenantRepository
    audit: AuditRepository
    events: EventRepository
    # --- #291 rrq letter: the bank party, the letter's generated document and its approval
    parties: PartyRepository
    generated: GeneratedDocumentRepository
    approvals: ApprovalRepository


class LetterDrafter(Protocol):
    """The document engine (compose, ADR 0052): the letter is a generated document."""

    async def generate(self, req: GenerateRequest) -> GeneratedDocumentRead: ...


class LetterProposer(Protocol):
    """Approvals (hard rule 2): nothing leaves the company without one."""

    async def propose(self, data: ProposalCreate) -> ProposalOutcome: ...


class RealisationRequestService:
    def __init__(
        self,
        ctx: TenantContext,
        repos: RealisationRequestRepositories,
        numbering: NumberingService,
        notes: InvoiceLifecycleService,
        realisation: RealisationService,
        *,
        drafter: LetterDrafter,
        proposer: LetterProposer,
    ) -> None:
        self._drafter = drafter
        self._proposer = proposer
        self._ctx = ctx
        self._r = repos
        self._numbering = numbering
        self._notes = notes
        self._realisation = realisation

    async def _tenant(self) -> Tenant | None:
        return await self._r.tenants.get(self._ctx.tenant_id)

    # ================================================================ checks

    @staticmethod
    def _rule(pack: CountryPack, kind: Kind) -> RealisationRequestRule:
        rule = request_rule(pack.realisation, kind)
        if rule is None:
            raise _conflict(
                "request_not_in_pack",
                {"pack": pack.code},
                pack=pack.code,
                kind=_kind_label(kind).lower(),
            )
        return rule

    @staticmethod
    def _check_kind_fields(
        kind: Kind, *, requested_date: date | None, amount: Decimal | None, sent: set[str]
    ) -> None:
        if kind is Kind.EXTENSION:
            if "amount" in sent and amount is not None:
                raise _unprocessable("field_not_for_kind", field="amount", kind=_kind_label(kind))
            if requested_date is None:
                raise _unprocessable("requested_date_required")
        else:
            if "requested_date" in sent and requested_date is not None:
                raise _unprocessable(
                    "field_not_for_kind", field="requested_date", kind=_kind_label(kind)
                )
            if amount is None:
                raise _unprocessable("amount_required")

    @staticmethod
    def _check_precision(amount: Decimal, currency: str) -> None:
        if not fits_minor_unit(amount, currency):
            raise _unprocessable("amount_precision", currency=currency, places=digits(currency))

    async def _invoices(
        self, pack: CountryPack, ids: Sequence[uuid.UUID]
    ) -> builtins.list[Invoice]:
        """The request's invoices, locked, in allocation order: in this workspace (and the
        member's entities), open, exports the pack tracks realisation for, one currency, one
        legal entity."""
        found = await self._r.requests.invoices(ids, lock=True)
        if len(found) != len(ids):
            raise _unprocessable("invoice_not_found")
        invoices = sorted(found.values(), key=_invoice_order)
        for invoice in invoices:
            if InvoiceStatus(invoice.status) not in OPEN_INVOICE_STATUSES:
                raise _unprocessable(
                    "invoice_not_open",
                    ref=invoice.ref or "(draft)",
                    status=invoice.status.replace("_", " "),
                )
            if pack.realisation_for(TradeDirection(invoice.trade_direction)) is None:
                raise _unprocessable("invoice_not_tracked", ref=invoice.ref or "(draft)")
        if len({i.currency for i in invoices}) > 1:
            raise _unprocessable("mixed_currency")
        # A request (and the credit notes it books) belongs to one legal entity (ADR 0130).
        if len({i.entity_id for i in invoices}) > 1:
            raise _unprocessable("mixed_entity")
        return invoices

    async def _records(
        self, pack: CountryPack, ids: Sequence[uuid.UUID], invoices: Sequence[Invoice]
    ) -> builtins.list[RealisationRecord]:
        found = await self._r.requests.records(ids, lock=True)
        if len(found) != len(ids):
            raise _unprocessable("realisation_not_found")
        refs = {i.id: i.ref or "(draft)" for i in invoices}
        records = [found[i] for i in ids]
        names = await self._r.requests.invoice_refs([r.invoice_id for r in records])
        for record in records:
            name = refs.get(record.invoice_id) or names.get(record.invoice_id) or str(record.id)
            if record.status != RealisationStatus.OPEN.value:
                raise _unprocessable("realisation_not_open", ref=name, status=record.status)
            if record.pack_code != pack.code:
                raise _unprocessable(
                    "realisation_other_pack", ref=name, pack=record.pack_code, home=pack.code
                )
            if record.invoice_id not in refs:
                raise _unprocessable("realisation_other_invoice", ref=name)
        return records

    async def _check_not_live(
        self,
        kind: Kind,
        invoices: Sequence[Invoice],
        records: Sequence[RealisationRecord],
        *,
        exclude: uuid.UUID | None = None,
    ) -> None:
        conflicts = await self._r.requests.live_conflicts(
            kind=kind.value,
            statuses=[s.value for s in LIVE_REQUEST_STATUSES],
            invoice_ids=[i.id for i in invoices],
            realisation_ids=[r.id for r in records],
            exclude=exclude,
        )
        if not conflicts:
            return
        first = conflicts[0]
        refs = {i.id: i.ref or "(draft)" for i in invoices}
        if first.invoice_id is not None:
            what = refs.get(first.invoice_id, "An invoice")
        else:
            what = "A realisation record"
        raise _conflict(
            "request_exists",
            {"request": first.request_ref},
            ref=what,
            request=first.request_ref,
            kind=_kind_label(kind).lower(),
            status=_status_label(first.request_status).lower(),
        )

    @staticmethod
    def _deadlines(
        pack: CountryPack, invoices: Sequence[Invoice], records: Sequence[RealisationRecord]
    ) -> builtins.list[date]:
        """The current deadlines a request moves: each linked record's, and each invoice's by
        the pack's period for its date and currency."""
        out = [r.deadline for r in records if r.deadline is not None]
        for invoice in invoices:
            scheme = pack.realisation_for(TradeDirection(invoice.trade_direction))
            if scheme is None:
                continue
            months = scheme.deadline_months_for(invoice.issue_date, invoice.currency)
            if months:
                out.append(add_months(invoice.issue_date, months))
        return out

    def _check_requested_date(self, requested: date, deadlines: Sequence[date]) -> None:
        if deadlines and requested <= max(deadlines):
            raise _unprocessable("requested_date_not_later", deadline=max(deadlines).isoformat())

    @staticmethod
    def _owed(invoices: Sequence[Invoice]) -> Decimal:
        return sum(
            (
                i.outstanding_amount
                for i in invoices
                if InvoiceStatus(i.status) in OPEN_INVOICE_STATUSES
            ),
            Decimal(0),
        )

    @staticmethod
    def _warnings(
        rule: RealisationRequestRule,
        *,
        today: date,
        currency: str,
        invoices: Sequence[Invoice],
        amount: Decimal | None,
        requested_date: date | None,
        deadlines: Sequence[date],
    ) -> builtins.list[dict[str, Any]]:
        facts = RequestFacts(
            on=today,
            currency=currency,
            invoices=tuple(
                RequestInvoice(
                    ref=i.ref or "(draft)",
                    currency=i.currency,
                    total=i.total_amount,
                    base_currency=i.booked_base_currency,
                    base_total=_base_total(i),
                )
                for i in invoices
            ),
            amount=amount,
            requested_date=requested_date,
            current_deadline=max(deadlines) if deadlines else None,
        )
        return [_warning(f) for f in check_request(rule, facts)]

    # ================================================================ writes

    async def create(self, data: RealisationRequestCreate) -> RealisationRequestRead:
        tenant = await self._tenant()
        pack = pack_for(tenant)
        kind = data.kind
        rule = self._rule(pack, kind)
        self._check_kind_fields(
            kind,
            requested_date=data.requested_date,
            amount=data.amount,
            sent=set(data.model_fields_set),
        )
        invoices = await self._invoices(pack, _unique(data.invoice_ids))
        records = await self._records(pack, _unique(data.realisation_ids), invoices)
        await self._check_not_live(kind, invoices, records)
        currency = invoices[0].currency
        outstanding = self._owed(invoices)
        deadlines = self._deadlines(pack, invoices, records)
        if kind is Kind.EXTENSION:
            assert data.requested_date is not None
            self._check_requested_date(data.requested_date, deadlines)
        else:
            assert data.amount is not None
            self._check_precision(data.amount, currency)
            if data.amount > outstanding:
                raise _unprocessable(
                    "amount_exceeds_outstanding", outstanding=fmt(outstanding, currency)
                )
        today = tenant_today(tenant)
        entity_id = invoices[0].entity_id
        request = RealisationRequest(
            id=new_id(),
            tenant_id=self._ctx.tenant_id,
            entity_id=entity_id,
            ref=await self._numbering.next(SERIES, entity_id=entity_id),
            kind=kind.value,
            status=Status.DRAFT.value,
            pack_code=pack.code,
            reason=data.reason,
            requested_date=data.requested_date if kind is Kind.EXTENSION else None,
            amount=data.amount if kind is not Kind.EXTENSION else None,
            currency=currency,
            outstanding=outstanding,
            warnings=self._warnings(
                rule,
                today=today,
                currency=currency,
                invoices=invoices,
                amount=data.amount,
                requested_date=data.requested_date,
                deadlines=deadlines,
            ),
            version=1,
            created_by=self._ctx.actor_id,
            updated_by=self._ctx.actor_id,
        )
        request = await self._r.requests.add(request)
        for position, invoice in enumerate(invoices):
            await self._r.requests.add_invoice(
                RealisationRequestInvoice(
                    id=new_id(),
                    tenant_id=self._ctx.tenant_id,
                    request_id=request.id,
                    invoice_id=invoice.id,
                    position=position,
                    outstanding_at_request=invoice.outstanding_amount,
                )
            )
        for record in records:
            await self._r.requests.add_link(
                RealisationRequestLink(
                    id=new_id(),
                    tenant_id=self._ctx.tenant_id,
                    request_id=request.id,
                    realisation_id=record.id,
                )
            )
        await self._r.requests.flush()
        summary = _text("created", kind=_kind_label(kind.value), ref=request.ref)
        detail = (
            f" to {data.requested_date.isoformat()}"
            if data.requested_date
            else f" for {fmt(data.amount, currency)}"
            if data.amount is not None
            else ""
        )
        await self._r.audit.record(
            self._ctx,
            action=AuditAction.CREATE,
            subject_type=SUBJECT,
            subject_id=request.id,
            summary=(summary + detail + " on " + ", ".join(i.ref or "" for i in invoices))[:300],
            changes=changes_between({}, _snapshot(request)),
        )
        await self._event(request, "realisation_request.created")
        return await self._fresh(request)

    async def update(
        self, request_id: uuid.UUID, data: RealisationRequestUpdate, *, expected_version: int
    ) -> RealisationRequestRead:
        request = await self._r.requests.get_one(request_id, lock=True)
        if request is None:
            raise NotFoundError(_text("not_found"))
        current = Status(request.status)
        sent = set(data.model_fields_set)
        target = data.status if "status" in sent and data.status is not None else None
        if target is current:
            target = None
        # Status before version (a repeated action with an old ETag still gets the 409).
        if current not in LIVE_REQUEST_STATUSES:
            if target is not None:
                raise self._invalid(current, target)
            raise _conflict(
                "request_closed", {"status": current.value}, status=_status_label(current).lower()
            )
        if target is not None and target not in REQUEST_TRANSITIONS[current]:
            raise self._invalid(current, target)
        ensure_version(expected_version, request.version)
        kind = Kind(request.kind)
        if "decided_on" in sent and data.decided_on is not None and target not in DECIDED:
            raise _unprocessable("decided_on_without_decision")
        requested_date = data.requested_date if "requested_date" in sent else request.requested_date
        amount = data.amount if "amount" in sent else request.amount
        self._check_kind_fields(kind, requested_date=requested_date, amount=amount, sent=sent)

        before = _snapshot(request)
        if "reason" in sent and data.reason is not None:
            request.reason = data.reason
        if "bank_reference" in sent:
            request.bank_reference = data.bank_reference
        if "decision_note" in sent:
            request.decision_note = data.decision_note
        terms_changed = requested_date != request.requested_date or amount != request.amount
        request.requested_date = requested_date
        request.amount = amount

        tenant = await self._tenant()
        today = tenant_today(tenant)
        approving = target is Status.APPROVED
        rows: builtins.list[RealisationRequestInvoice] = []
        invoices: builtins.list[Invoice] = []
        if terms_changed or approving:
            rows = (await self._r.requests.invoice_rows([request.id], lock=True))[request.id]
            found = await self._r.requests.invoices([r.invoice_id for r in rows], lock=True)
            invoices = [found[r.invoice_id] for r in rows]
            assert request.currency is not None
            pack = get_pack(request.pack_code)
            links = (await self._r.requests.link_rows([request.id]))[request.id]
            records = list(
                (await self._r.requests.records([lk.realisation_id for lk in links])).values()
            )
            deadlines = self._deadlines(pack, invoices, records)
            if kind is Kind.EXTENSION:
                assert requested_date is not None
                self._check_requested_date(requested_date, deadlines)
            else:
                assert amount is not None
                self._check_precision(amount, request.currency)
                owed = self._owed(invoices)
                if amount > owed:
                    error = _conflict if approving and not terms_changed else _unprocessable
                    raise error(
                        "amount_exceeds_outstanding", outstanding=fmt(owed, request.currency)
                    )
            if terms_changed:
                rule = request_rule(pack.realisation, kind)
                request.warnings = (
                    self._warnings(
                        rule,
                        today=today,
                        currency=request.currency,
                        invoices=invoices,
                        amount=amount,
                        requested_date=requested_date,
                        deadlines=deadlines,
                    )
                    if rule is not None
                    else []
                )

        if target in DECIDED:
            # A decision already taken: not in the future (it dates the credit notes). It may
            # predate the request, which is often recorded after the bank answered.
            if data.decided_on is not None and data.decided_on > today:
                raise _unprocessable("decided_on_in_future", today=today.isoformat())
            request.decided_on = data.decided_on or today
        if approving and not request.bank_reference:
            raise _unprocessable("bank_reference_required")
        if target is not None:
            request.status = target.value

        changes = changes_between(before, _snapshot(request))
        if not changes and not terms_changed:
            return await self._fresh(request)
        request.version += 1
        request.updated_by = self._ctx.actor_id
        await self._r.requests.flush()
        if approving:
            await self._approve(request, kind, rows, invoices)
            changes = changes_between(before, _snapshot(request))
        if target is not None:
            summary = _text("status_changed", ref=request.ref, status=_status_label(target).lower())
            event = f"realisation_request.{target.value}"
        else:
            summary = _text("updated", ref=request.ref)
            event = "realisation_request.updated"
        await self._r.audit.record(
            self._ctx,
            action=AuditAction.UPDATE,
            subject_type=SUBJECT,
            subject_id=request.id,
            summary=summary[:300],
            changes=changes,
        )
        await self._event(request, event, fields=sorted(changes))
        return await self._fresh(request)

    @staticmethod
    def _invalid(current: Status, target: Status) -> ConflictError:
        return _conflict(
            "invalid_transition",
            {"status": current.value, "to": target.value},
            status=_status_label(current).lower(),
            to=_status_label(target).lower(),
        )

    async def _approve(
        self,
        request: RealisationRequest,
        kind: Kind,
        rows: Sequence[RealisationRequestInvoice],
        invoices: Sequence[Invoice],
    ) -> None:
        """Record the bank's approval: move deadlines, or book the credit notes."""
        assert request.bank_reference is not None
        assert request.decided_on is not None
        scheme = get_pack(request.pack_code).realisation
        rule = request_rule(scheme, kind)
        bank = rule.authority if rule is not None else _text("default_authority")
        if kind is Kind.EXTENSION:
            assert request.requested_date is not None
            request.extended_deadline = request.requested_date
            links = (await self._r.requests.link_rows([request.id]))[request.id]
            await self._realisation.apply_extension(
                [lk.realisation_id for lk in links],
                request.requested_date,
                occurred_on=request.decided_on,
                reference=request.bank_reference,
                summary=_text(
                    "extension_entry", bank=bank, reference=request.bank_reference, ref=request.ref
                ),
            )
            await self._r.requests.flush()
            return
        assert request.amount is not None
        reason = _text(
            "note_reason_write_off" if kind is Kind.WRITE_OFF else "note_reason_reduction",
            bank=bank,
            reference=request.bank_reference,
            ref=request.ref,
        )
        capacities = [
            i.outstanding_amount if InvoiceStatus(i.status) in OPEN_INVOICE_STATUSES else Decimal(0)
            for i in invoices
        ]
        for row, share in zip(rows, allocate(request.amount, capacities), strict=True):
            if share <= 0:
                continue
            note = await self._notes.create_note(
                row.invoice_id,
                InvoiceNoteCreate(
                    kind=InvoiceNoteKind.CREDIT,
                    amount=share,
                    reason=reason[:500],
                    note_date=request.decided_on,
                ),
            )
            row.credit_note_id = note.id
            row.credited_amount = share
        await self._r.requests.flush()

    # ================================================================ the letter (#291)

    async def draft_letter(self, request_id: uuid.UUID) -> RealisationRequestRead:
        """Draft the letter to the bank from the request through the document engine: a new
        draft version when one exists (the letter keeps its number)."""
        request = await self._r.requests.get_one(request_id, lock=True)
        if request is None:
            raise NotFoundError(_text("not_found"))
        self._ensure_draft(request)
        generated = await self._drafter.generate(
            GenerateRequest(
                type=ComposeDocType.REALISATION_REQUEST, realisation_request_id=request.id
            )
        )
        previous = request.letter_document_id
        if previous == generated.document_id:
            return await self._fresh(request)  # nothing changed: no audit row, no event
        request.letter_document_id = generated.document_id
        request.version += 1
        request.updated_by = self._ctx.actor_id
        await self._r.requests.flush()
        await self._r.audit.record(
            self._ctx,
            action=AuditAction.UPDATE,
            subject_type=SUBJECT,
            subject_id=request.id,
            summary=_text("letter_drafted", ref=request.ref)[:300],
            changes={
                "letter_document_id": {
                    "from": str(previous) if previous else None,
                    "to": str(generated.document_id),
                }
            },
        )
        await self._event(
            request,
            "realisation_request.letter_drafted",
            document_id=str(generated.document_id),
            generated_document_id=str(generated.id),
        )
        return await self._fresh(request)

    async def send(
        self, request_id: uuid.UUID, data: RealisationRequestSend, *, expected_version: int
    ) -> RealisationRequestRead:
        """Propose sending the finalised letter by email to the bank's contacts. Nothing leaves
        until the approval is approved; the request becomes `sent` when the outbox delivers it
        (post-send hook, ADR 0750). A pending approval of this request is not asked twice."""
        request = await self._r.requests.get_one(request_id, lock=True)
        if request is None:
            raise NotFoundError(_text("not_found"))
        self._ensure_draft(request)
        ensure_version(expected_version, request.version)
        if request.letter_document_id is None:
            raise _conflict("letter_missing")
        letter = await self._r.generated.by_document(request.letter_document_id)
        if letter is None:
            raise _conflict("letter_missing")
        if letter.status != GeneratedStatus.ISSUED.value:
            raise _conflict("letter_not_final")
        bank = await self._r.parties.get_live(data.bank_party_id)
        if bank is None:
            raise _unprocessable("bank_party_not_found")
        bank_name = bank.display_name or bank.legal_name
        if PartyRole.BANK.value not in bank.roles:
            raise _unprocessable("bank_party_role", name=bank_name)
        if request.approval_id is not None:
            existing = await self._r.approvals.get(request.approval_id)
            if existing is not None and existing.status == ApprovalStatus.PENDING.value:
                return await self._fresh(request)
            if existing is not None and existing.status in _ON_ITS_WAY:
                # Approved, not yet delivered (the request is still a draft): no second email.
                raise _conflict("send_in_progress")
        kind = _kind_label(request.kind)
        body = (data.message + "\n\n" if data.message else "") + _text(
            "send_body", number=letter.doc_number, kind=kind.lower(), ref=request.ref
        )
        outcome = await self._proposer.propose(
            ProposalCreate(
                automation=AutomationKey.DOCUMENT_DRAFTING,
                action_type=ActionType.SEND_DOCUMENT,
                summary=_text("send_summary", ref=request.ref, bank=bank_name)[:300],
                subject_type=SUBJECT,
                subject_id=request.id,
                channel=Channel.EMAIL,
                recipient_party_id=bank.id,
                recipient_contact_ids=_unique(data.contact_ids),
                payload={
                    "subject": _text("send_subject", kind=kind, ref=request.ref),
                    "body": body,
                    "attachments": [str(letter.document_id)],
                },
                reasoning=Reasoning(
                    trigger=_text("send_trigger", ref=request.ref),
                    reasoning=_text("send_reasoning"),
                    if_approved=_text("send_if_approved", bank=bank_name),
                ),
                entity_id=request.entity_id,
            )
        )
        request.approval_id = outcome.approval.id
        request.version += 1
        request.updated_by = self._ctx.actor_id
        await self._r.requests.flush()
        await self._r.audit.record(
            self._ctx,
            action=AuditAction.SEND,
            subject_type=SUBJECT,
            subject_id=request.id,
            summary=_text("send_summary", ref=request.ref, bank=bank_name)[:300],
            changes={"approval_id": {"from": None, "to": str(outcome.approval.id)}},
        )
        await self._event(
            request,
            "realisation_request.send_proposed",
            approval_id=str(outcome.approval.id),
            bank_party_id=str(bank.id),
        )
        return await self._fresh(request)

    @staticmethod
    def _ensure_draft(request: RealisationRequest) -> None:
        if request.status != Status.DRAFT.value:
            raise _conflict(
                "request_not_draft",
                {"status": request.status},
                status=_status_label(request.status).lower(),
            )

    # ================================================================ reads

    async def list(
        self,
        *,
        kind: Kind | None,
        statuses: Sequence[Status] | None,
        realisation_id: uuid.UUID | None,
        invoice_id: uuid.UUID | None,
        cursor: str | None,
        limit: int | None,
    ) -> Page[RealisationRequestRead]:
        rows, next_cursor = await self._r.requests.search(
            kind=kind.value if kind else None,
            statuses=[s.value for s in statuses] if statuses else None,
            realisation_id=realisation_id,
            invoice_id=invoice_id,
            cursor=cursor,
            limit=limit,
        )
        return Page(items=await self._reads(rows), next_cursor=next_cursor)

    async def get(self, request_id: uuid.UUID) -> RealisationRequestRead:
        request = await self._r.requests.get_one(request_id)
        if request is None:
            raise NotFoundError(_text("not_found"))
        return (await self._reads([request]))[0]

    async def _fresh(self, request: RealisationRequest) -> RealisationRequestRead:
        await self._r.requests.refresh(request)
        return (await self._reads([request]))[0]

    async def _reads(
        self, rows: Sequence[RealisationRequest]
    ) -> builtins.list[RealisationRequestRead]:
        ids = [r.id for r in rows]
        invoice_rows = await self._r.requests.invoice_rows(ids)
        link_rows = await self._r.requests.link_rows(ids)
        invoice_refs = await self._r.requests.invoice_refs(
            [i.invoice_id for group in invoice_rows.values() for i in group]
        )
        record_refs = await self._r.requests.record_refs(
            [lk.realisation_id for group in link_rows.values() for lk in group]
        )
        note_refs = await self._r.requests.note_refs(
            [i.credit_note_id for group in invoice_rows.values() for i in group if i.credit_note_id]
        )
        return [
            self._read(
                r,
                invoice_rows.get(r.id, []),
                link_rows.get(r.id, []),
                invoice_refs,
                record_refs,
                note_refs,
            )
            for r in rows
        ]

    @staticmethod
    def _read(
        r: RealisationRequest,
        invoices: Sequence[RealisationRequestInvoice],
        links: Sequence[RealisationRequestLink],
        invoice_refs: dict[uuid.UUID, str | None],
        record_refs: dict[uuid.UUID, str | None],
        note_refs: dict[uuid.UUID, str],
    ) -> RealisationRequestRead:
        rule = request_rule(get_pack(r.pack_code).realisation, Kind(r.kind))
        declarations = [record_refs.get(lk.realisation_id) for lk in links]
        return RealisationRequestRead(
            id=r.id,
            ref=r.ref,
            kind=Kind(r.kind),
            kind_label=_kind_label(r.kind),
            status=Status(r.status),
            status_label=_status_label(r.status),
            pack_code=r.pack_code,
            entity_id=r.entity_id,
            authority=rule.authority if rule is not None else None,
            invoice_ids=[i.invoice_id for i in invoices],
            invoices=[
                RequestInvoiceRead(
                    invoice_id=i.invoice_id,
                    invoice_ref=invoice_refs.get(i.invoice_id),
                    outstanding_at_request=i.outstanding_at_request,
                    credit_note_id=i.credit_note_id,
                    credit_note_ref=note_refs.get(i.credit_note_id) if i.credit_note_id else None,
                    credited_amount=i.credited_amount,
                )
                for i in invoices
            ],
            realisation_ids=[lk.realisation_id for lk in links],
            declaration_refs=list(dict.fromkeys(d for d in declarations if d)),
            reason=r.reason,
            requested_date=r.requested_date,
            extended_deadline=r.extended_deadline,
            amount=r.amount,
            currency=r.currency,
            outstanding=r.outstanding,
            letter_document_id=r.letter_document_id,
            approval_id=r.approval_id,
            bank_reference=r.bank_reference,
            decided_on=r.decided_on,
            decision_note=r.decision_note,
            warnings=[RequestWarningRead.model_validate(w) for w in r.warnings],
            credit_note_ids=[i.credit_note_id for i in invoices if i.credit_note_id],
            version=r.version,
            created_at=r.created_at,
            updated_at=r.updated_at,
        )

    async def _event(self, request: RealisationRequest, event: str, **payload: Any) -> None:
        await self._r.events.append(
            self._ctx,
            type=event,
            subject_type=SUBJECT,
            subject_id=request.id,
            payload={
                "ref": request.ref,
                "kind": request.kind,
                "status": request.status,
                "label": copy.REALISATION_REQUEST_EVENTS[event],
                **payload,
            },
        )

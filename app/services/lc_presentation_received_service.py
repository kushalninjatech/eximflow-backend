"""Presentations received under an import LC (#350, ADR 0397 §9).

Our bank tells us the supplier presented documents, lists any discrepancies and asks whether we
waive them. A person records the notice (no AI), then decides: a clean presentation is accepted at
once, discrepant documents go through the never-automatic `accept_lc_discrepancies` approval (it
commits payment), a refusal needs a reason. An accepted presentation is made payable by drafting a
payment out through `OutgoingPaymentService.create` (ADR 0122, unchanged); the payment's own
`recorded` / `cancelled` events move the presentation to `paid` or back to `accepted`
(`lc_presentation_hooks`). Events carry references and statuses, never amounts (ADR 0025 §5).
"""

from __future__ import annotations

import uuid
from collections.abc import Sequence
from datetime import UTC, date, datetime, time
from decimal import Decimal
from enum import StrEnum
from typing import Any, Final, Protocol
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from app.core import clock, copy
from app.core.approval_constants import ActionType, ApprovalStatus, AutomationKey
from app.core.constants import AuditAction, TimerStatus
from app.core.exceptions import ConflictError, NotFoundError, UnprocessableError
from app.core.http import ensure_version
from app.core.money_constants import OutgoingPaymentKind, OutgoingPaymentMethod
from app.core.provenance import ContentProvenance, Provenance
from app.core.rules_constants import (
    LC_PRESENTATION_DECISION_TIMER,
    LCPresentationReceivedStatus,
    LCRole,
    LCStatus,
    ShipmentTerm,
)
from app.core.tenancy import TenantContext
from app.models.lc_presentation_received import LCPresentationReceived
from app.models.letter_of_credit import LetterOfCredit
from app.repositories.activity import AuditRepository, EventRepository
from app.repositories.lc_presentation_received import LCPresentationReceivedRepository
from app.repositories.letter_of_credit import DrawnTotals
from app.repositories.reliability import TimerRepository
from app.rules.lc.lifecycle import APPLICANT_ACTIVE_STATUSES
from app.rules.lc.utilisation import utilisation
from app.schemas.approval import MoneyIn, ProposalCreate, ProposalOutcome, Reasoning
from app.schemas.auth import CurrentUser
from app.schemas.lc_presentations_received import (
    LCPresentationCancelIn,
    LCPresentationDecideIn,
    LCPresentationPayableIn,
    LCPresentationReceivedCreate,
    LCPresentationReceivedRead,
    LCPresentationReceivedUpdate,
    LCPresentationUnderReview,
    PresentationDecision,
    PresentationDiscrepancy,
    PresentedDocument,
)
from app.schemas.money import OutgoingPaymentCreate, OutgoingPaymentRead
from app.services.approval_service import InternalDecision
from app.services.calendars.business_days import CountryCalendar, calendar_for

SUBJECT: Final = "lc_presentation_received"
Status = LCPresentationReceivedStatus
# 09:00 workspace time, like the bank-bill maturity reminder (ADR 0100 §5).
REMINDER_HOUR: Final = time(9, 0)
_C = copy.LC_PRESENTATIONS_RECEIVED


class Move(StrEnum):
    """Every way a presentation's status changes."""

    ACCEPT = "accept"
    REFUSE = "refuse"
    APPROVAL_APPROVED = "approval_approved"
    APPROVAL_REJECTED = "approval_rejected"
    PAYABLE = "payable"
    PAYMENT_RECORDED = "payment_recorded"
    PAYMENT_CANCELLED = "payment_cancelled"
    CANCEL = "cancel"


# The status machine (ADR 0397 §9): (move, from) -> to. `accept` from `received` goes to
# `accepted` when clean and to `under_review` (an approval) when discrepant.
_MOVES: Final[dict[tuple[Move, Status], Status]] = {
    (Move.REFUSE, Status.RECEIVED): Status.REFUSED,
    (Move.APPROVAL_APPROVED, Status.UNDER_REVIEW): Status.ACCEPTED,
    (Move.APPROVAL_REJECTED, Status.UNDER_REVIEW): Status.RECEIVED,
    (Move.PAYABLE, Status.ACCEPTED): Status.PAYABLE,
    (Move.PAYMENT_RECORDED, Status.PAYABLE): Status.PAID,
    (Move.PAYMENT_CANCELLED, Status.PAYABLE): Status.ACCEPTED,
    (Move.PAYMENT_CANCELLED, Status.PAID): Status.ACCEPTED,
    (Move.CANCEL, Status.RECEIVED): Status.CANCELLED,
    (Move.CANCEL, Status.REFUSED): Status.CANCELLED,
    # Waiting for an approval that will never be decided (expired, or no longer wanted): the
    # pending approval is closed as rejected with it.
    (Move.CANCEL, Status.UNDER_REVIEW): Status.CANCELLED,
}
EDITABLE: Final = frozenset({Status.RECEIVED})
UNDECIDED: Final = frozenset({Status.RECEIVED, Status.UNDER_REVIEW})


def next_status(move: Move, current: Status, *, discrepant: bool = False) -> Status | None:
    """Where `move` takes a presentation in `current`; None when it isn't allowed."""
    if move is Move.ACCEPT:
        if current is not Status.RECEIVED:
            return None
        return Status.UNDER_REVIEW if discrepant else Status.ACCEPTED
    return _MOVES.get((move, current))


def available_balance(maximum: Decimal, drawn: Decimal, pending: Decimal) -> Decimal:
    """What the LC still has for a presentation not yet drawn: maximum - drawn - pending. Not
    floored (#635): an over-draw shows as a negative balance."""
    return maximum - drawn - pending


def lc_available(
    lc: LetterOfCredit,
    totals: DrawnTotals,
    pending: dict[tuple[uuid.UUID, uuid.UUID], Decimal],
    presentation_id: uuid.UUID,
) -> Decimal:
    """The available balance of `lc` for one presentation: the LC utilisation's maximum and
    drawn (opening drawn amount included, as `LetterOfCreditService` computes them), less the
    other presentations of the LC waiting for approval (never this one)."""
    u = utilisation(
        amount=lc.amount,
        currency=lc.currency,
        tolerance_plus_pct=lc.tolerance_plus_pct,
        tolerance_minus_pct=lc.tolerance_minus_pct,
        partial_shipments=ShipmentTerm(lc.partial_shipments) if lc.partial_shipments else None,
        drawn=totals.drawn + lc.opening_drawn_amount,
        settled=totals.settled + lc.opening_settled_amount,
    )
    others = sum(
        (
            amount
            for (lc_id, pid), amount in pending.items()
            if lc_id == lc.id and pid != presentation_id
        ),
        Decimal(0),
    )
    return available_balance(u.maximum, u.drawn, others)


def reminder_day(due: date, calendar: CountryCalendar) -> date:
    """One business day before the bank's deadline (weekends and public holidays roll back)."""
    day = date.fromordinal(due.toordinal() - 1)
    while not calendar.is_business_day(day):
        day = date.fromordinal(day.toordinal() - 1)
    return day


def at_nine(day: date, zone: str | None) -> datetime:
    """09:00 on `day` in the workspace's time zone, as UTC."""
    try:
        tz = ZoneInfo(zone or "UTC")
    except (ZoneInfoNotFoundError, ValueError):
        tz = ZoneInfo("UTC")
    return datetime.combine(day, REMINDER_HOUR, tzinfo=tz).astimezone(UTC)


def reminder_due(due: date, *, zone: str | None, country: str, now: datetime) -> datetime:
    """When the decision reminder fires: 09:00 one business day before `due`, or now if that
    moment has passed."""
    at = at_nine(reminder_day(due, calendar_for(country, due)), zone)
    return max(at, now)


def timer_key(presentation_id: uuid.UUID) -> str:
    return f"{LC_PRESENTATION_DECISION_TIMER}:{presentation_id}"


def task_key(timer: str, decision_due_on: date) -> str:
    """The reminder task's dedupe key: one task per presentation and deadline date."""
    return f"{timer}:{decision_due_on.isoformat()}"


class Proposer(Protocol):
    """`ApprovalService`: proposing, and closing a subject's pending internal approvals."""

    async def propose(self, data: ProposalCreate) -> ProposalOutcome: ...

    async def settle_internal(
        self,
        subject_type: str,
        subject_id: uuid.UUID,
        *,
        approved: bool,
        actor: CurrentUser,
        reason: str | None = None,
    ) -> list[uuid.UUID]: ...


class PaymentDrafter(Protocol):
    """`OutgoingPaymentService.create` (ADR 0122): its rules and errors apply unchanged."""

    async def create(
        self, data: OutgoingPaymentCreate, *, entity_id: uuid.UUID | None = None
    ) -> OutgoingPaymentRead: ...


class LCPresentationReceivedService:
    def __init__(
        self,
        ctx: TenantContext,
        presentations: LCPresentationReceivedRepository,
        timers: TimerRepository,
        audit: AuditRepository,
        events: EventRepository,
        *,
        approvals: Proposer | None = None,
        payments: PaymentDrafter | None = None,
        actor: CurrentUser | None = None,
    ) -> None:
        self._ctx = ctx
        self._repo = presentations
        self._timers = timers
        self._audit = audit
        self._events = events
        self._approvals = approvals
        self._payments = payments
        # The member acting (closes a pending approval when a presentation is cancelled).
        self._actor = actor

    # ------------------------------------------------------------ reads

    async def list_for_lc(self, lc_id: uuid.UUID) -> list[LCPresentationReceivedRead]:
        await self._lc(lc_id)
        return await self._reads(await self._repo.for_lc(lc_id))

    async def get(self, presentation_id: uuid.UUID) -> LCPresentationReceivedRead:
        return await self._read(await self._require(presentation_id))

    # ------------------------------------------------------------ record and edit

    async def create(
        self, lc_id: uuid.UUID, data: LCPresentationReceivedCreate
    ) -> LCPresentationReceivedRead:
        lc = await self._lc(lc_id, lock=True)
        if (
            lc.role != LCRole.APPLICANT.value
            or LCStatus(lc.status) not in APPLICANT_ACTIVE_STATUSES
        ):
            raise ConflictError(
                _C["lc_not_applicant_or_not_open"],
                details={"code": "lc_not_applicant_or_not_open", "status": lc.status},
            )
        _check_currency(lc, data.currency)
        reference = data.reference
        await self._check_reference(lc.id, reference)
        p = await self._repo.add(
            LCPresentationReceived(
                tenant_id=self._ctx.tenant_id,
                letter_of_credit_id=lc.id,
                reference=reference,
                notified_on=data.notified_on,
                amount=data.amount,
                currency=data.currency,
                documents=[d.model_dump(mode="json") for d in data.documents],
                discrepancies=[d.model_dump(mode="json") for d in data.discrepancies],
                decision_due_on=data.decision_due_on,
                status=Status.RECEIVED.value,
                created_by=self._ctx.actor_id,
                updated_by=self._ctx.actor_id,
            )
        )
        await self._schedule(p)
        await self._log(
            p,
            AuditAction.CREATE,
            _C["created"].format(reference=p.reference, lc=_number(lc)),
            "created",
        )
        return await self._read(p)

    async def update(
        self,
        presentation_id: uuid.UUID,
        data: LCPresentationReceivedUpdate,
        *,
        expected_version: int,
    ) -> LCPresentationReceivedRead:
        p = await self._require(presentation_id, lock=True)
        status = Status(p.status)
        if status not in EDITABLE:
            raise ConflictError(
                _C["presentation_locked"].format(status=_label(status)),
                details={"code": "presentation_locked", "status": status.value},
            )
        ensure_version(expected_version, p.version)
        sent = data.model_fields_set
        changes: dict[str, Any] = {}
        lc = await self._lc(p.letter_of_credit_id)
        if "currency" in sent and data.currency is not None:
            _check_currency(lc, data.currency)
        if "reference" in sent and data.reference is not None and data.reference != p.reference:
            await self._check_reference(lc.id, data.reference, exclude=p.id)
        for field in ("reference", "notified_on", "amount", "currency"):
            value = getattr(data, field)
            if field in sent and value is not None and value != getattr(p, field):
                changes[field] = {"from": _json(getattr(p, field)), "to": _json(value)}
                setattr(p, field, value)
        if "documents" in sent and data.documents is not None:
            new_docs = [d.model_dump(mode="json") for d in data.documents]
            if new_docs != p.documents:
                changes["documents"] = {"from": p.documents, "to": new_docs}
                p.documents = new_docs
        if "discrepancies" in sent and data.discrepancies is not None:
            new_disc = [d.model_dump(mode="json") for d in data.discrepancies]
            if new_disc != p.discrepancies:
                changes["discrepancies"] = {"from": p.discrepancies, "to": new_disc}
                p.discrepancies = new_disc
        due_changed = "decision_due_on" in sent and data.decision_due_on != p.decision_due_on
        if due_changed:
            changes["decision_due_on"] = {
                "from": _json(p.decision_due_on),
                "to": _json(data.decision_due_on),
            }
            p.decision_due_on = data.decision_due_on
        if not changes:
            return await self._read(p)
        p.version += 1
        p.updated_by = self._ctx.actor_id
        await self._repo.flush()
        await self._repo.refresh(p)  # updated_at is set by the database
        if due_changed:
            if p.decision_due_on is None:
                await self._timers.cancel_for_subject(SUBJECT, p.id)
            else:
                await self._schedule(p)
        await self._log(
            p,
            AuditAction.UPDATE,
            _C["updated"].format(reference=p.reference),
            "updated",
            changes=changes,
            fields=sorted(changes),
        )
        return await self._read(p)

    # ------------------------------------------------------------ decide

    async def decide(
        self, presentation_id: uuid.UUID, data: LCPresentationDecideIn, *, expected_version: int
    ) -> LCPresentationReceivedRead | LCPresentationUnderReview:
        p = await self._require(presentation_id, lock=True)
        current = Status(p.status)
        move = Move.ACCEPT if data.decision is PresentationDecision.ACCEPT else Move.REFUSE
        to = next_status(move, current, discrepant=bool(p.discrepancies))
        # Status before version: an old ETag still gets the meaningful 409.
        if to is None:
            raise ConflictError(
                _C["presentation_not_decidable"].format(status=_label(current)),
                details={"code": "presentation_not_decidable", "status": current.value},
            )
        ensure_version(expected_version, p.version)
        # #635: accepting more than the LC still has needs a reason (the LC is locked after the
        # presentation, so two acceptances can't both fit).
        override: str | None = None
        over = Decimal(0)
        if move is Move.ACCEPT:
            lc = await self._lc(p.letter_of_credit_id, lock=True)
            totals, pending = await self._repo.balance_inputs([lc.id])
            available = lc_available(lc, totals.get(lc.id, DrawnTotals()), pending, p.id)
            if _exceeds(p.amount, available):
                override = (data.reason or "").strip()
                if not override:
                    raise UnprocessableError(
                        _C["presentation_exceeds_available"].format(
                            currency=p.currency,
                            amount=_fixed(p.amount),
                            available=_fixed(available),
                        ),
                        details={
                            "code": "presentation_exceeds_available",
                            "currency": p.currency,
                            "amount": _fixed(p.amount),
                            "available": _fixed(available),
                        },
                    )
                over = p.amount - available
        flag: dict[str, Any] = {"exceeds_available": True} if override else {}
        if move is Move.REFUSE:
            reason = _reason(data.reason)
            await self._move(
                p,
                current,
                to,
                _C["refused"].format(reference=p.reference, reason=reason),
                "decided",
                reason=reason,
                decided=True,
            )
            return await self._read(p)
        if to is Status.ACCEPTED:
            await self._move(
                p,
                current,
                to,
                _C["accepted_over_available"].format(reference=p.reference, reason=override)
                if override
                else _C["accepted"].format(reference=p.reference),
                "decided",
                reason=override,
                decided=True,
                **flag,
            )
            return await self._read(p)
        approval_id = await self._propose(p, override=override, over=over)
        p.approval_id = approval_id
        await self._move(
            p,
            current,
            to,
            _C["accept_proposed_over_available"].format(reference=p.reference, reason=override)
            if override
            else _C["accept_proposed"].format(reference=p.reference),
            "decided",
            reason=override,
            approval_id=str(approval_id),
            **flag,
        )
        result = LCPresentationUnderReview(approval_id=approval_id, status=to)
        result.set_version(p.version)
        return result

    async def _propose(
        self, p: LCPresentationReceived, *, override: str | None = None, over: Decimal = Decimal(0)
    ) -> uuid.UUID:
        if self._approvals is None:  # pragma: no cover - wired in deps
            raise RuntimeError("LCPresentationReceivedService needs an ApprovalService")
        lc = await self._lc(p.letter_of_credit_id)
        amount = format(p.amount, "f")
        # The version the presentation will have once it waits for approval: the applier
        # accepts it only at that version.
        version = p.version + 1
        base_key = f"lc_presentation:{p.id}:{p.version}"
        payload: dict[str, Any] = {
            "presentation_id": str(p.id),
            "lc_id": str(lc.id),
            "version": version,
            "currency": p.currency,
            "amount": amount,
        }
        reasoning = _C["approval_reasoning"].format(
            count=len(p.discrepancies), currency=p.currency, amount=amount
        )
        if override:
            # #635: the approver sees that this is above the LC's available balance, and why.
            payload |= {"exceeds_available": True, "override_reason": override}
            reasoning += _C["approval_over_available"].format(
                currency=p.currency, over=_fixed(over), reason=override
            )
        proposal = ProposalCreate(
            automation=AutomationKey.COLLECTIONS,
            action_type=ActionType.ACCEPT_LC_DISCREPANCIES,
            summary=_C["approval_summary"].format(reference=p.reference, lc=_number(lc))[:300],
            subject_type=SUBJECT,
            subject_id=p.id,
            payload=payload,
            reasoning=Reasoning(
                trigger=copy.ACTION_LABELS[ActionType.ACCEPT_LC_DISCREPANCIES.value],
                reasoning=reasoning[:2000],
                if_approved=_C["approval_if_approved"],
            ),
            money=MoneyIn(amount=p.amount, currency=p.currency),
            dedupe_key=base_key,
            trigger_provenance=Provenance.PERSON,
            content_provenance=ContentProvenance.TEMPLATE,
        )
        # No expiry is set on this approval today. If one is added, an `approval.expired` hook must
        # move the presentation back to `received` (until then a stuck one is cancelled, which
        # closes its approval).
        outcome = await self._approvals.propose(proposal)
        # A rejected or expired approval for the same version is followed by a new one.
        while outcome.approval.status is not ApprovalStatus.PENDING:
            key = f"{base_key}:after:{outcome.approval.id}"
            outcome = await self._approvals.propose(proposal.model_copy(update={"dedupe_key": key}))
        return outcome.approval.id

    async def apply_decision(self, decision: InternalDecision, actor: CurrentUser) -> None:
        """The approved or rejected `accept_lc_discrepancies`."""
        presentation_id, version = _target(decision)
        p = await self._repo.locked(presentation_id)
        if p is None:
            raise _changed(None)
        current = Status(p.status)
        ours = current is Status.UNDER_REVIEW and p.approval_id == decision.approval_id
        if not decision.approved:
            # Rejecting always succeeds; the presentation goes back only if it still waits for
            # this approval.
            if ours:
                p.approval_id = None
                # #635: an over-balance reason belongs to that proposal only.
                p.decision_reason = None
                await self._move(
                    p,
                    current,
                    Status.RECEIVED,
                    _C["approval_rejected"].format(reference=p.reference),
                    "decided",
                    approval_id=str(decision.approval_id),
                )
            else:
                await self._audit.record(
                    self._ctx,
                    action=AuditAction.UPDATE,
                    subject_type=SUBJECT,
                    subject_id=p.id,
                    summary=_C["stale_rejection"].format(reference=p.reference)[:500],
                    changes={"approval_id": {"from": str(decision.approval_id), "to": None}},
                )
            return
        if not ours or p.version != version:
            raise _changed(current)
        await self._move(
            p,
            current,
            Status.ACCEPTED,
            _C["accepted"].format(reference=p.reference),
            "decided",
            decided=True,
            decided_by=actor.user_id,
            approval_id=str(decision.approval_id),
        )

    # ------------------------------------------------------------ payable

    async def set_payable(
        self, presentation_id: uuid.UUID, data: LCPresentationPayableIn, *, expected_version: int
    ) -> LCPresentationReceivedRead:
        if self._payments is None:  # pragma: no cover - wired in deps
            raise RuntimeError("LCPresentationReceivedService needs an OutgoingPaymentService")
        p = await self._require(presentation_id, lock=True)
        current = Status(p.status)
        to = next_status(Move.PAYABLE, current)
        if to is None:
            raise ConflictError(
                _C["presentation_not_payable"].format(status=_label(current)),
                details={"code": "presentation_not_payable", "status": current.value},
            )
        ensure_version(expected_version, p.version)
        if data.due_date is None:
            raise UnprocessableError(_C["due_date_required"], details={"code": "due_date_required"})
        lc = await self._lc(p.letter_of_credit_id)
        if lc.beneficiary_party_id is None:
            raise UnprocessableError(_C["supplier_required"], details={"code": "supplier_required"})
        # The payment's own rules apply; any error it raises propagates and nothing is written.
        payment = await self._payments.create(
            OutgoingPaymentCreate(
                kind=OutgoingPaymentKind.PAYMENT,
                payee_party_id=lc.beneficiary_party_id,
                purchase_order_id=lc.purchase_order_id,
                bill_reference=p.reference,
                amount=p.amount,
                currency=p.currency,
                payment_date=data.due_date,
                method=OutgoingPaymentMethod.BANK_TRANSFER,
                notes=_C["payment_notes"].format(lc=_number(lc), reference=p.reference),
                record=False,
            ),
            # #962: the liability belongs to the LC's entity, so the payment's own purchase-order
            # check runs there whatever entity the caller is working in.
            entity_id=lc.entity_id,
        )
        p.due_date = data.due_date
        p.outgoing_payment_id = payment.id
        await self._move(
            p,
            current,
            to,
            _C["payable"].format(
                reference=p.reference, due_date=data.due_date.isoformat(), payment=payment.ref
            ),
            "payable",
            due_date=data.due_date.isoformat(),
            outgoing_payment_id=str(payment.id),
            outgoing_payment_ref=payment.ref,
        )
        return await self._read(p)

    # ------------------------------------------------------------ the payment's own events

    async def payment_recorded(self, outgoing_payment_id: uuid.UUID, ref: str | None) -> None:
        p = await self._repo.by_outgoing_payment(outgoing_payment_id)
        if p is None:
            return
        current = Status(p.status)
        to = next_status(Move.PAYMENT_RECORDED, current)
        if to is None:
            return
        # The draft may have been edited before it was recorded: only a payment that pays this
        # presentation (amount, currency, the LC's supplier) settles it.
        # #635: the presentation, its LC and the payment may be in another legal entity than the
        # member recording the payment; they are found by the payment's exact link.
        lc = await self._repo.lc(p.letter_of_credit_id, all_entities=True)
        if lc is None:
            raise NotFoundError(
                copy.LETTERS_OF_CREDIT["not_found"], context={"lc_id": str(p.letter_of_credit_id)}
            )
        payment = await self._repo.payment(outgoing_payment_id, all_entities=True)
        if payment is None or (
            payment.amount != p.amount
            or payment.currency != p.currency
            or payment.payee_party_id != lc.beneficiary_party_id
        ):
            await self._audit.record(
                self._ctx,
                action=AuditAction.UPDATE,
                subject_type=SUBJECT,
                subject_id=p.id,
                summary=_C["payment_mismatch"].format(reference=p.reference, payment=ref or "-")[
                    :500
                ],
            )
            await self._events.append(
                self._ctx,
                type=f"{SUBJECT}.payment_mismatch",
                subject_type=SUBJECT,
                subject_id=p.id,
                payload={
                    "reference": p.reference,
                    "letter_of_credit_id": str(p.letter_of_credit_id),
                    "status": p.status,
                    "outgoing_payment_id": str(outgoing_payment_id),
                    "outgoing_payment_ref": ref,
                },
            )
            return
        await self._move(
            p,
            current,
            to,
            _C["paid"].format(reference=p.reference, payment=ref or "-"),
            "paid",
            outgoing_payment_id=str(outgoing_payment_id),
        )

    async def payment_cancelled(self, outgoing_payment_id: uuid.UUID, ref: str | None) -> None:
        p = await self._repo.by_outgoing_payment(outgoing_payment_id)
        if p is None:
            return
        current = Status(p.status)
        to = next_status(Move.PAYMENT_CANCELLED, current)
        if to is None:
            return
        p.outgoing_payment_id = None
        p.due_date = None
        await self._move(
            p,
            current,
            to,
            _C["reverted"].format(reference=p.reference, payment=ref or "-"),
            "reverted",
            outgoing_payment_id=str(outgoing_payment_id),
        )

    # ------------------------------------------------------------ cancel

    async def cancel(
        self, presentation_id: uuid.UUID, data: LCPresentationCancelIn, *, expected_version: int
    ) -> LCPresentationReceivedRead:
        p = await self._require(presentation_id, lock=True)
        current = Status(p.status)
        to = next_status(Move.CANCEL, current)
        if to is None:
            raise ConflictError(
                _C["presentation_not_cancellable"].format(status=_label(current)),
                details={"code": "presentation_not_cancellable", "status": current.value},
            )
        ensure_version(expected_version, p.version)
        reason = _reason(data.reason)
        closed: list[uuid.UUID] = []
        if current is Status.UNDER_REVIEW:
            if self._approvals is None or self._actor is None:  # pragma: no cover - wired in deps
                raise RuntimeError("Cancelling under review needs an ApprovalService and an actor")
            closed = await self._approvals.settle_internal(
                SUBJECT, p.id, approved=False, actor=self._actor, reason=reason
            )
        await self._move(
            p,
            current,
            to,
            _C["cancelled"].format(reference=p.reference, reason=reason),
            "cancelled",
            # A refused presentation keeps the refusal's reason; the cancel reason is audited.
            reason=None if current is Status.REFUSED else reason,
            cancel_reason=reason,
            closed_approvals=[str(a) for a in closed],
        )
        return await self._read(p)

    # ------------------------------------------------------------ helpers

    async def _move(
        self,
        p: LCPresentationReceived,
        current: Status,
        to: Status,
        summary: str,
        event: str,
        *,
        reason: str | None = None,
        decided: bool = False,
        decided_by: uuid.UUID | None = None,
        **extra: Any,
    ) -> None:
        p.status = to.value
        if reason is not None:
            p.decision_reason = reason
        if decided:
            p.decided_at = clock.now()
            p.decided_by = decided_by or self._ctx.actor_id
        p.version += 1
        p.updated_by = self._ctx.actor_id
        await self._repo.flush()
        await self._repo.refresh(p)  # updated_at is set by the database
        if to not in UNDECIDED:
            await self._timers.cancel_for_subject(SUBJECT, p.id)
        await self._log(
            p,
            AuditAction.UPDATE,
            summary,
            event,
            changes={"status": {"from": current.value, "to": to.value}},
            **{"from": current.value, **extra},
        )

    async def _schedule(self, p: LCPresentationReceived) -> None:
        if p.decision_due_on is None:
            return
        # The calendar of the legal entity the LC belongs to (else the workspace's country).
        zone, country = await self._repo.locale(self._ctx.tenant_id, p.entity_id)
        due_at = reminder_due(p.decision_due_on, zone=zone, country=country, now=clock.now())
        payload = {"decision_due_on": p.decision_due_on.isoformat()}
        # One timer per presentation, moved when the date changes: a cleared one is revived
        # (`rearm`), and one that already fired for an earlier date fires again for the new date
        # (its task is keyed by the date, so a re-dated deadline gets its own reminder).
        timer = await self._timers.schedule(
            tenant_id=self._ctx.tenant_id,
            kind=LC_PRESENTATION_DECISION_TIMER,
            subject_type=SUBJECT,
            subject_id=p.id,
            due_at=due_at,
            payload=payload,
            dedupe_key=timer_key(p.id),
            rearm=True,
        )
        if timer.status != TimerStatus.PENDING.value:
            await self._repo.rearm_timer(timer, due_at=due_at, payload=payload)

    async def _log(
        self,
        p: LCPresentationReceived,
        action: AuditAction,
        summary: str,
        event: str,
        *,
        changes: dict[str, Any] | None = None,
        **payload: Any,
    ) -> None:
        await self._audit.record(
            self._ctx,
            action=action,
            subject_type=SUBJECT,
            subject_id=p.id,
            summary=summary[:500],
            changes=changes,
        )
        # References and statuses only, never amounts (ADR 0025 §5).
        await self._events.append(
            self._ctx,
            type=f"{SUBJECT}.{event}",
            subject_type=SUBJECT,
            subject_id=p.id,
            payload={
                "reference": p.reference,
                "letter_of_credit_id": str(p.letter_of_credit_id),
                "status": p.status,
                "version": p.version,
                **payload,
            },
        )

    async def _require(
        self, presentation_id: uuid.UUID, *, lock: bool = False
    ) -> LCPresentationReceived:
        p = await (self._repo.locked(presentation_id) if lock else self._repo.get(presentation_id))
        if p is None:
            raise NotFoundError(_C["not_found"], context={"presentation_id": str(presentation_id)})
        return p

    async def _lc(self, lc_id: uuid.UUID, *, lock: bool = False) -> LetterOfCredit:
        lc = await self._repo.lc(lc_id, lock=lock)
        if lc is None:
            raise NotFoundError(copy.LETTERS_OF_CREDIT["not_found"], context={"lc_id": str(lc_id)})
        return lc

    async def _check_reference(
        self, lc_id: uuid.UUID, reference: str, *, exclude: uuid.UUID | None = None
    ) -> None:
        if await self._repo.reference_taken(lc_id, reference, exclude=exclude):
            raise ConflictError(
                _C["presentation_reference_taken"].format(reference=reference),
                details={"code": "presentation_reference_taken"},
            )

    async def _read(self, p: LCPresentationReceived) -> LCPresentationReceivedRead:
        return (await self._reads([p]))[0]

    async def _reads(
        self, rows: Sequence[LCPresentationReceived]
    ) -> list[LCPresentationReceivedRead]:
        numbers = await self._repo.lc_numbers([r.letter_of_credit_id for r in rows])
        refs = await self._repo.payment_refs(
            [r.outgoing_payment_id for r in rows if r.outgoing_payment_id is not None]
        )
        balances = await self._balances(rows)
        return [
            LCPresentationReceivedRead(
                id=r.id,
                letter_of_credit_id=r.letter_of_credit_id,
                lc_number=numbers.get(r.letter_of_credit_id),
                reference=r.reference,
                notified_on=r.notified_on,
                amount=r.amount,
                currency=r.currency,
                documents=[PresentedDocument.model_validate(d) for d in r.documents],
                discrepancies=[PresentationDiscrepancy.model_validate(d) for d in r.discrepancies],
                discrepant=bool(r.discrepancies),
                available_balance=balances.get(r.id),
                exceeds_available=_exceeds(r.amount, balances.get(r.id)),
                decision_due_on=r.decision_due_on,
                status=Status(r.status),
                decision_reason=r.decision_reason,
                decided_at=r.decided_at,
                approval_id=r.approval_id,
                due_date=r.due_date,
                outgoing_payment_id=r.outgoing_payment_id,
                outgoing_payment_ref=refs.get(r.outgoing_payment_id)
                if r.outgoing_payment_id
                else None,
                version=r.version,
                created_at=r.created_at,
                updated_at=r.updated_at,
            )
            for r in rows
        ]

    async def _balances(self, rows: Sequence[LCPresentationReceived]) -> dict[uuid.UUID, Decimal]:
        """#635: the available balance of each undecided presentation (received, under review);
        the others have none. Constant queries for a page."""
        open_rows = [r for r in rows if Status(r.status) in UNDECIDED]
        if not open_rows:
            return {}
        lc_ids = list({r.letter_of_credit_id for r in open_rows})
        lcs = await self._repo.lcs(lc_ids)
        totals, pending = await self._repo.balance_inputs(lc_ids)
        return {
            r.id: lc_available(
                lcs[r.letter_of_credit_id],
                totals.get(r.letter_of_credit_id, DrawnTotals()),
                pending,
                r.id,
            )
            for r in open_rows
            if r.letter_of_credit_id in lcs
        }


class LCDiscrepancyAcceptanceApplier:
    """`ApprovalApplier` for `accept_lc_discrepancies`: approved → `accepted` at the version the
    approver saw (409 `presentation_changed` otherwise); rejected → back to `received`."""

    def __init__(self, presentations: LCPresentationReceivedService) -> None:
        self._presentations = presentations

    async def apply(self, decision: InternalDecision, actor: CurrentUser) -> None:
        await self._presentations.apply_decision(decision, actor)


def _target(decision: InternalDecision) -> tuple[uuid.UUID, int]:
    try:
        presentation_id = uuid.UUID(str(decision.payload["presentation_id"]))
        version = int(str(decision.payload["version"]))
    except (KeyError, TypeError, ValueError) as exc:
        raise _changed(None) from exc
    if decision.subject_id is not None and decision.subject_id != presentation_id:
        raise _changed(None)
    return presentation_id, version


def _changed(status: Status | None) -> ConflictError:
    return ConflictError(
        _C["presentation_changed"],
        details={"code": "presentation_changed", "status": status.value if status else None},
    )


def _check_currency(lc: LetterOfCredit, currency: str) -> None:
    if currency != lc.currency:
        raise UnprocessableError(
            _C["presentation_currency_mismatch"].format(currency=lc.currency),
            details={"code": "presentation_currency_mismatch", "currency": lc.currency},
        )


def _reason(reason: str | None) -> str:
    text = (reason or "").strip()
    if not text:
        raise UnprocessableError(_C["reason_required"], details={"code": "reason_required"})
    return text


def _exceeds(amount: Decimal, available: Decimal | None) -> bool:
    """Strictly more than the available balance (equal fits); False when there is none."""
    return available is not None and amount > available


def _fixed(amount: Decimal) -> str:
    """An amount as the API shows it (four places)."""
    return format(amount.quantize(Decimal("0.0001")), "f")


def _label(status: Status) -> str:
    return copy.LC_PRESENTATION_STATUS_LABELS.get(status.value, status.value).lower()


def _number(lc: LetterOfCredit) -> str:
    return lc.lc_number or copy.LC_LIFECYCLE["no_number"]


def _json(value: object) -> object:
    if isinstance(value, date):
        return value.isoformat()
    if value is None or isinstance(value, str | int):
        return value
    return str(value)

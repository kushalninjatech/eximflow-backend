"""Commissions payable: accruing what a sales representative has earned, listing what is owed and
settling it through a drafted payment out (ADR 0411, #260).

An accrual is made per invoice when the order's agreement says it is earned: on finalising the
invoice (`invoice_finalised`) or on each receipt allocated to it, pro rata (`payment_received`).
The basis is the invoice's FOB value (its value less the freight and insurance the Incoterm puts in
the price, in the invoice's share of the order) or its full value, times the rate; a fixed amount
per unit is multiplied by the units invoiced; a fixed amount per order accrues once. Amounts are
rounded once, half up, to the minor unit of the currency (ADR 0023). A credit note on an invoice
accrued when finalised, and an undone receipt match, accrue the matching negative amount.

Accruals are idempotent per (agreement, source event, source reference). Settling creates one
drafted payment out to the representative (never paid by EximFlow, hard rule 2); recording that
payment settles the accruals, cancelling it frees them. Amounts are finance-sensitive: readers who
can't see costs and margins on sales orders (ADR 0145) read them as null and may not settle.
Events and audit entries carry references and statuses, never amounts.
"""

from __future__ import annotations

import builtins
import uuid
from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from decimal import Decimal
from typing import TYPE_CHECKING

from app.core import clock
from app.core.access_policy import AccessPolicy, FieldClass, SensitiveResource, field_visible
from app.core.constants import AuditAction
from app.core.copy.commissions_payable import COMMISSION_PAYABLE, COMMISSION_PAYABLE_EVENTS
from app.core.exceptions import ConflictError, NotFoundError, UnprocessableError
from app.core.money_constants import (
    CommissionAccrualStatus,
    CommissionSourceEvent,
    OutgoingPaymentKind,
    OutgoingPaymentMethod,
    OutgoingPaymentPurpose,
)
from app.core.order_constants import CommissionBasis, CommissionEarnedOn
from app.core.payment_constants import InvoiceKind, InvoiceNoteKind, InvoiceNoteStatus
from app.core.tenancy import TenantContext
from app.models.commission import CommissionAgreement
from app.models.commission_accrual import COMMISSION_ACCRUAL_SUBJECT, CommissionAccrual
from app.models.orders import SalesOrder
from app.models.payments import Invoice
from app.repositories.activity import AuditRepository, EventRepository
from app.repositories.commission_accrual import CommissionAccrualRepository
from app.schemas.commission import (
    CommissionAccrualRead,
    CommissionSettleResult,
    CommissionSummaryRow,
)
from app.schemas.money import OutgoingPaymentCreate
from app.schemas.pagination import Page
from app.services.order_support import costs_hidden_error
from app.services.payments.money import round_money

if TYPE_CHECKING:
    from app.services.outgoing_payment_service import OutgoingPaymentService

SUBJECT = COMMISSION_ACCRUAL_SUBJECT
HUNDRED = Decimal(100)
ZERO = Decimal(0)
ONE = Decimal(1)
_Status = CommissionAccrualStatus
_Source = CommissionSourceEvent
# Accruals a cancelled invoice takes back (earned by the invoice itself, not by its receipts).
_ON_INVOICE = (_Source.INVOICE_FINALISED.value, _Source.ORDER_FIRST_INVOICE.value)


# ================================================================ pure rules


def fob_share(
    invoice_total: Decimal,
    order_total: Decimal | None,
    freight: Decimal | None,
    insurance: Decimal | None,
    currency: str,
) -> Decimal:
    """The invoice's FOB value: its value less its share of the order's freight and insurance.
    Those charges are on the order only when the Incoterm puts them in the price (pricing rules);
    an order without a total or charges has an FOB value equal to the invoice's."""
    charges = (freight or ZERO) + (insurance or ZERO)
    if order_total is None or order_total <= ZERO or charges <= ZERO:
        return round_money(invoice_total, currency)
    taken = round_money(invoice_total * min(charges, order_total) / order_total, currency)
    return round_money(invoice_total - taken, currency)


def share_of(part: Decimal, whole: Decimal) -> Decimal:
    """`part / whole`, never more than 1 (a receipt can't earn more than the invoice)."""
    if whole <= ZERO:
        return ZERO
    return min(part / whole, ONE)


def rate_commission(basis: Decimal, rate_pct: Decimal, share: Decimal, currency: str) -> Decimal:
    """`basis x share x rate%`, rounded once."""
    return round_money(basis * share * rate_pct / HUNDRED, currency)


def unit_commission(per_unit: Decimal, units: Decimal, share: Decimal, currency: str) -> Decimal:
    """`per unit x units x share`, rounded once."""
    return round_money(per_unit * units * share, currency)


@dataclass(frozen=True)
class Earning:
    """What one event earns: the figure it was worked out on and the commission."""

    basis_amount: Decimal
    amount: Decimal
    currency: str
    source_event: str
    source_ref: uuid.UUID


@dataclass(frozen=True)
class _Facts:
    invoice: Invoice
    order: SalesOrder
    agreement: CommissionAgreement


@dataclass(frozen=True)
class _Refs:
    agents: dict[uuid.UUID, str]
    orders: dict[uuid.UUID, str]
    invoices: dict[uuid.UUID, str | None]
    notes: dict[uuid.UUID, str]


def _note_step(note_id: uuid.UUID, step: int) -> uuid.UUID:
    """The source reference of a credit note's `step`-th adjustment (stable, so replays agree)."""
    return uuid.uuid5(note_id, f"adjust:{step}")


def _text(key: str) -> str:
    return str(COMMISSION_PAYABLE[key])


def _error(
    key: str, error: type[ConflictError | UnprocessableError | NotFoundError], **params: str
) -> Exception:
    return error(_text(key).format(**params), details={"code": key})


class CommissionAccrualService:
    def __init__(
        self,
        ctx: TenantContext,
        repo: CommissionAccrualRepository,
        audit: AuditRepository,
        events: EventRepository,
        *,
        policy: AccessPolicy | None = None,
        payments: OutgoingPaymentService | None = None,
    ) -> None:
        self._ctx = ctx
        self._repo = repo
        self._audit = audit
        self._events = events
        self._policy = policy
        self._payments = payments

    # ================================================================ visibility

    @property
    def amounts_visible(self) -> bool:
        """Commission is a cost of the sale that shows its margin: visible to readers who see both
        costs and margins on sales orders (ADR 0411, ADR 0145 policy). Hooks run without a policy
        and see everything."""
        if self._policy is None:
            return True
        return all(
            field_visible(self._policy, c, SensitiveResource.SALES_ORDER)
            for c in (FieldClass.COST, FieldClass.MARGIN)
        )

    # ================================================================ earning (event hooks)

    async def _facts(self, invoice_id: uuid.UUID) -> _Facts | None:
        invoice = await self._repo.invoice(invoice_id)
        if (
            invoice is None
            or invoice.kind != InvoiceKind.COMMERCIAL.value
            or invoice.sales_order_id is None
        ):
            return None
        order = await self._repo.sales_order(invoice.sales_order_id)
        if order is None or order.agent_id is None or order.commission_agreement_id is None:
            return None
        agreement = await self._repo.agreement(order.commission_agreement_id)
        if agreement is None:
            return None
        return _Facts(invoice, order, agreement)

    async def _units(self, f: _Facts) -> Decimal:
        """Units on the invoice: what its shipment carries, else the order's units in the
        invoice's share of the order."""
        if f.invoice.shipment_id is not None:
            return await self._repo.shipped_quantity(f.invoice.shipment_id)
        ordered = await self._repo.ordered_quantity(f.order.id)
        total = f.order.total_amount
        if total is None or total <= ZERO:
            return ordered
        return ordered * share_of(f.invoice.total_amount, total)

    async def _fee_earned(self, f: _Facts) -> bool:
        """Whether the order's once-only fee stands: its net is above zero. A fee taken back (its
        invoice cancelled, its receipt match undone) can be earned again by the next event."""
        fees = await self._repo.fee_rows(f.agreement.id, f.order.id)
        if not fees:
            return False
        back = await self._repo.by_source_ref(
            [_Source.INVOICE_CANCELLED.value, _Source.ALLOCATION_REVERSED.value],
            [r.id for r in fees],
        )
        return sum((r.amount for r in (*fees, *back)), ZERO) > ZERO

    async def _earning(
        self,
        f: _Facts,
        *,
        share: Decimal,
        event: _Source,
        ref: uuid.UUID,
        sign: int = 1,
    ) -> Earning | None:
        """The commission an event earns on the invoice (negative with `sign=-1`); None when the
        agreement earns nothing on it (a zero amount, or a per-order fee that is already due)."""
        a = f.agreement
        basis = CommissionBasis(a.basis)
        sign_ = Decimal(sign)
        if basis in (CommissionBasis.FOB_VALUE, CommissionBasis.INVOICE_VALUE):
            assert a.rate_pct is not None
            currency = f.invoice.currency
            if basis is CommissionBasis.FOB_VALUE:
                value = fob_share(
                    f.invoice.total_amount,
                    f.order.total_amount,
                    f.order.freight_amount,
                    f.order.insurance_total,
                    currency,
                )
            else:
                value = round_money(f.invoice.total_amount, currency)
            amount = rate_commission(value, a.rate_pct, share, currency)
            basis_amount = round_money(value * share, currency)
        elif basis is CommissionBasis.FIXED_PER_UNIT:
            assert a.amount is not None
            assert a.currency is not None
            currency = a.currency
            units = await self._units(f)
            amount = unit_commission(a.amount, units, share, currency)
            basis_amount = (units * share).quantize(Decimal("0.0001"))
        else:
            assert a.amount is not None
            assert a.currency is not None
            if sign < 0:
                return None  # a fixed fee per order is not taken back by a credit note
            if await self._fee_earned(f):
                return None
            currency = a.currency
            amount = round_money(a.amount, currency)
            basis_amount = amount
            event = _Source.ORDER_FIRST_INVOICE
        if amount == ZERO:
            return None
        return Earning(basis_amount * sign_, amount * sign_, currency, event.value, ref)

    async def _book(
        self, f: _Facts, earning: Earning, *, label_key: str
    ) -> CommissionAccrual | None:
        """Write the accrual unless that event was accrued before; audit and event it."""
        assert f.order.agent_id is not None
        row = await self._repo.insert_once(
            {
                "tenant_id": self._ctx.tenant_id,
                "agreement_id": f.agreement.id,
                "agent_id": f.order.agent_id,
                "sales_order_id": f.order.id,
                "invoice_id": f.invoice.id,
                "source_event": earning.source_event,
                "source_ref": earning.source_ref,
                "basis_amount": earning.basis_amount,
                "amount": earning.amount,
                "currency": earning.currency,
                "status": _Status.ACCRUED.value,
                "created_by": self._ctx.actor_id,
                "updated_by": self._ctx.actor_id,
            }
        )
        if row is None:
            return None
        await self._record(row, label_key, f.invoice.ref or "", f.order.ref)
        return row

    async def _record(
        self, row: CommissionAccrual, key: str, invoice_ref: str, order_ref: str
    ) -> None:
        await self._audit.record(
            self._ctx,
            action=AuditAction.CREATE,
            subject_type=SUBJECT,
            subject_id=row.id,
            summary=_text(key).format(invoice=invoice_ref, order=order_ref)[:300],
        )
        await self._event(row, f"commission.{key}")

    async def _event(self, row: CommissionAccrual, type_: str, **extra: str) -> None:
        # References and statuses only: the activity feed is workspace-wide (ADR 0025 §5).
        await self._events.append(
            self._ctx,
            type=type_,
            subject_type=SUBJECT,
            subject_id=row.id,
            payload={
                "label": COMMISSION_PAYABLE_EVENTS[type_],
                "status": row.status,
                "invoice_id": str(row.invoice_id),
                "sales_order_id": str(row.sales_order_id),
                **extra,
            },
        )

    async def on_invoice_issued(self, invoice_id: uuid.UUID) -> None:
        """An invoice was finalised: accrue in full when the agreement is earned on finalising."""
        f = await self._facts(invoice_id)
        if f is None or f.agreement.earned_on != CommissionEarnedOn.INVOICE_FINALISED.value:
            return
        earning = await self._earning(
            f, share=ONE, event=_Source.INVOICE_FINALISED, ref=f.invoice.id
        )
        if earning is not None:
            await self._book(f, earning, label_key="accrued")

    async def on_receipt_matched(self, payment_id: uuid.UUID) -> None:
        """A receipt was matched to invoices: accrue each new match, pro rata to what it settles
        of the invoice, when the agreement is earned on payment."""
        for allocation in await self._repo.allocations_of_payment(payment_id):
            f = await self._facts(allocation.invoice_id)
            if f is None or f.agreement.earned_on != CommissionEarnedOn.PAYMENT_RECEIVED.value:
                continue
            share = share_of(allocation.invoice_amount, f.invoice.total_amount)
            earning = await self._earning(
                f, share=share, event=_Source.PAYMENT_ALLOCATED, ref=allocation.id
            )
            if earning is not None:
                await self._book(f, earning, label_key="accrued")

    async def on_match_undone(self, allocation_id: uuid.UUID) -> None:
        """A receipt match was undone: take back what it accrued."""
        accrued = await self._repo.by_source_ref(
            [_Source.PAYMENT_ALLOCATED.value, _Source.ORDER_FIRST_INVOICE.value], [allocation_id]
        )
        for row in accrued:
            await self._take_back(row, _Source.ALLOCATION_REVERSED)

    async def on_invoice_cancelled(self, invoice_id: uuid.UUID) -> None:
        """A cancelled invoice earns nothing: take back what finalising it accrued."""
        for row in await self._repo.for_invoice(invoice_id, _ON_INVOICE):
            await self._take_back(row, _Source.INVOICE_CANCELLED)

    async def _take_back(self, row: CommissionAccrual, event: _Source) -> None:
        if row.amount <= ZERO:
            return
        reversal = await self._repo.insert_once(
            {
                "tenant_id": self._ctx.tenant_id,
                "agreement_id": row.agreement_id,
                "agent_id": row.agent_id,
                "sales_order_id": row.sales_order_id,
                "invoice_id": row.invoice_id,
                "source_event": event.value,
                "source_ref": row.id,
                "basis_amount": -row.basis_amount,
                "amount": -row.amount,
                "currency": row.currency,
                "status": _Status.ACCRUED.value,
                "created_by": self._ctx.actor_id,
                "updated_by": self._ctx.actor_id,
            }
        )
        if reversal is not None:
            refs = await self._refs([reversal])
            await self._record(
                reversal,
                "reversed",
                refs.invoices.get(reversal.invoice_id) or "",
                refs.orders.get(reversal.sales_order_id, ""),
            )

    async def on_credit_note(self, note_id: uuid.UUID) -> None:
        """Bring the commission taken back for a credit note in line with the note as it stands
        (issued, changed or cancelled): book the difference against what was booked before. A note
        on an invoice earned on payment takes back nothing: it covers only what is still unpaid, and
        nothing accrues until it is paid."""
        note = await self._repo.note(note_id)
        if note is None or note.kind != InvoiceNoteKind.CREDIT.value:
            return
        f = await self._facts(note.invoice_id)
        if f is None or f.agreement.earned_on != CommissionEarnedOn.INVOICE_FINALISED.value:
            return
        booked = await self._repo.by_source_ref([_Source.CREDIT_NOTE.value], [note.id])
        step = 1
        while more := await self._repo.by_source_ref(
            [_Source.CREDIT_NOTE_ADJUSTED.value], [_note_step(note.id, step)]
        ):
            booked += more
            step += 1
        share = (
            share_of(note.amount, f.invoice.total_amount)
            if note.status == InvoiceNoteStatus.ISSUED.value
            else ZERO
        )
        target = await self._earning(
            f, share=share, event=_Source.CREDIT_NOTE, ref=note.id, sign=-1
        )
        target_amount = target.amount if target else ZERO
        target_basis = target.basis_amount if target else ZERO
        delta = target_amount - sum((r.amount for r in booked), ZERO)
        if delta == ZERO:
            return
        currency = target.currency if target else booked[0].currency
        first = not booked
        earning = Earning(
            target_basis - sum((r.basis_amount for r in booked), ZERO),
            delta,
            currency,
            (_Source.CREDIT_NOTE if first else _Source.CREDIT_NOTE_ADJUSTED).value,
            note.id if first else _note_step(note.id, step),
        )
        await self._book(f, earning, label_key="reversed" if delta < ZERO else "accrued")

    # ================================================================ payment out follows

    async def _agrees(self, payment_id: uuid.UUID, rows: Sequence[CommissionAccrual]) -> bool:
        """The payment still pays exactly these accruals: same payee, currency and total."""
        payment = await self._repo.outgoing_payment(payment_id)
        if payment is None or not rows:
            return False
        return (
            payment.status != "cancelled"
            and {r.agent_id for r in rows} == {payment.payee_party_id}
            and {r.currency for r in rows} == {payment.currency}
            and sum((r.amount for r in rows), ZERO) == payment.amount
        )

    async def _release(self, rows: Sequence[CommissionAccrual]) -> None:
        for row in rows:
            await self._move(row, _Status.ACCRUED, None, "released")

    async def on_payment_recorded(self, payment_id: uuid.UUID) -> None:
        """The settlement's payment was recorded: its accruals are settled, but only while the
        payment still matches them (payee, currency, amount); otherwise they are owed again."""
        rows = [
            r
            for r in await self._repo.for_payment(payment_id, lock=True)
            if r.status == _Status.IN_SETTLEMENT.value
        ]
        if await self._agrees(payment_id, rows):
            for row in rows:
                await self._move(row, _Status.SETTLED, payment_id, "settled")
        else:
            await self._release(rows)

    async def on_payment_updated(self, payment_id: uuid.UUID) -> None:
        """The drafted payment was edited: when it no longer matches its accruals they are owed
        again (the payment stays; cancel or fix it separately)."""
        rows = [
            r
            for r in await self._repo.for_payment(payment_id, lock=True)
            if r.status == _Status.IN_SETTLEMENT.value
        ]
        if rows and not await self._agrees(payment_id, rows):
            await self._release(rows)

    async def on_payment_cancelled(self, payment_id: uuid.UUID) -> None:
        """The settlement's payment was cancelled: its accruals are owed again."""
        await self._release(await self._repo.for_payment(payment_id, lock=True))

    async def _move(
        self,
        row: CommissionAccrual,
        status: CommissionAccrualStatus,
        payment_id: uuid.UUID | None,
        key: str,
    ) -> None:
        before = row.status
        row.status = status.value
        row.outgoing_payment_id = payment_id
        row.version += 1
        row.updated_by = self._ctx.actor_id
        await self._repo.flush()
        await self._audit.record(
            self._ctx,
            action=AuditAction.UPDATE,
            subject_type=SUBJECT,
            subject_id=row.id,
            summary=_text(key)[:300],
            changes={"status": {"from": before, "to": row.status}},
        )
        await self._event(row, f"commission.{key}")

    # ================================================================ reads

    async def _refs(self, rows: Sequence[CommissionAccrual]) -> _Refs:
        return _Refs(
            agents=await self._repo.party_names({r.agent_id for r in rows}),
            orders=await self._repo.order_refs({r.sales_order_id for r in rows}),
            invoices=await self._repo.invoice_numbers({r.invoice_id for r in rows}),
            # A credit note's take-back row stores the note's id as its source reference.
            notes=await self._repo.credit_note_numbers(
                {r.source_ref for r in rows if r.source_event == _Source.CREDIT_NOTE.value}
            ),
        )

    async def _reads(
        self, rows: Sequence[CommissionAccrual]
    ) -> builtins.list[CommissionAccrualRead]:
        refs = await self._refs(rows)
        visible = self.amounts_visible
        return [
            CommissionAccrualRead(
                id=r.id,
                agent_id=r.agent_id,
                agent_name=refs.agents.get(r.agent_id),
                agreement_id=r.agreement_id,
                sales_order_id=r.sales_order_id,
                order_ref=refs.orders.get(r.sales_order_id),
                invoice_id=r.invoice_id,
                invoice_number=refs.invoices.get(r.invoice_id),
                source_event=r.source_event,
                reversed_by_note_id=r.source_ref if r.source_ref in refs.notes else None,
                reversed_by_note_number=refs.notes.get(r.source_ref),
                basis_amount=r.basis_amount if visible else None,
                amount=r.amount if visible else None,
                currency=r.currency,
                status=_Status(r.status),
                outgoing_payment_id=r.outgoing_payment_id,
                created_at=r.created_at,
                costs_visible=visible,
            )
            for r in rows
        ]

    async def list(
        self,
        *,
        agent_id: uuid.UUID | None,
        status: CommissionAccrualStatus | None,
        sales_order_id: uuid.UUID | None,
        cursor: str | None,
        limit: int | None,
    ) -> Page[CommissionAccrualRead]:
        rows, next_cursor = await self._repo.search(
            agent_id=agent_id,
            status=status.value if status else None,
            sales_order_id=sales_order_id,
            cursor=cursor,
            limit=limit,
        )
        return Page(items=await self._reads(rows), next_cursor=next_cursor)

    async def summary(self, *, agent_id: uuid.UUID | None) -> builtins.list[CommissionSummaryRow]:
        totals = await self._repo.totals(agent_id=agent_id)
        names = await self._repo.party_names({t[0] for t in totals})
        visible = self.amounts_visible
        grouped: dict[tuple[uuid.UUID, str], dict[str, Decimal]] = {}
        for agent, currency, status, amount in totals:
            grouped.setdefault((agent, currency), {})[status] = amount
        rows = [
            CommissionSummaryRow(
                agent_id=agent,
                agent_name=names.get(agent),
                currency=currency,
                accrued=by.get(_Status.ACCRUED.value, ZERO) if visible else None,
                in_settlement=by.get(_Status.IN_SETTLEMENT.value, ZERO) if visible else None,
                settled=by.get(_Status.SETTLED.value, ZERO) if visible else None,
                costs_visible=visible,
            )
            for (agent, currency), by in grouped.items()
        ]
        rows.sort(key=lambda r: ((r.agent_name or "").lower(), r.currency, str(r.agent_id)))
        return rows

    # ================================================================ settling

    async def settle(self, accrual_ids: Iterable[uuid.UUID]) -> CommissionSettleResult:
        """One drafted payment out to the representative for the accrued items given."""
        if not self.amounts_visible:
            raise costs_hidden_error()
        assert self._payments is not None
        ids = list(dict.fromkeys(accrual_ids))
        rows = await self._repo.many(ids, lock=True)
        if len(rows) != len(ids):
            raise _error("accrual_not_found", NotFoundError)
        not_accrued = [r for r in rows if r.status != _Status.ACCRUED.value]
        if not_accrued:
            raise ConflictError(
                _text("accrual_not_settleable"),
                details={
                    "code": "accrual_not_settleable",
                    "accrual_ids": [str(r.id) for r in not_accrued],
                },
            )
        if len({r.agent_id for r in rows}) > 1:
            raise _error("agent_mismatch", UnprocessableError)
        currencies = {r.currency for r in rows}
        if len(currencies) > 1:
            raise _error("currency_mismatch", UnprocessableError)
        currency = next(iter(currencies))
        total = sum((r.amount for r in rows), ZERO)
        if total <= ZERO:
            raise _error("settlement_not_positive", UnprocessableError)
        payment = await self._payments.create(
            OutgoingPaymentCreate(
                kind=OutgoingPaymentKind.PAYMENT,
                payee_party_id=rows[0].agent_id,
                amount=total,
                currency=currency,
                payment_date=clock.now().date(),
                method=OutgoingPaymentMethod.BANK_TRANSFER,
                notes=_text("settle_note").format(count=str(len(rows))),
            )
        )
        await self._repo.set_payment_purpose(payment.id, OutgoingPaymentPurpose.COMMISSION.value)
        for row in rows:
            await self._move(row, _Status.IN_SETTLEMENT, payment.id, "in_settlement")
        return CommissionSettleResult(
            outgoing_payment_id=payment.id, accruals=await self._reads(rows)
        )

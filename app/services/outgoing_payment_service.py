"""Payments out: supplier advances and payments, recorded, never made (ADR 0122; hard rule 2).

drafted → recorded → cancelled (with a reason); drafted → cancelled. A recorded payment is a fact:
only its notes and references change. What we pay suppliers is a cost (ADR 0025): every read
needs cost visibility (403 `costs_hidden`). Events carry references and statuses, never amounts.
"""

from __future__ import annotations

import builtins
import uuid
from collections.abc import Sequence
from decimal import Decimal
from typing import TYPE_CHECKING, Any

from app.core import clock, copy
from app.core.buying_constants import VendorBillStatus
from app.core.constants import AuditAction, PartyRole
from app.core.diff import changes_between
from app.core.exceptions import ConflictError, NotFoundError, UnprocessableError
from app.core.http import ensure_version
from app.core.ids import new_id
from app.core.money_constants import (
    OutgoingPaymentKind,
    OutgoingPaymentMethod,
    OutgoingPaymentStatus,
    OutgoingPaymentTransition,
)
from app.core.order_constants import PurchaseOrderStatus
from app.core.subjects import SubjectType
from app.core.tenancy import TenantContext
from app.models.money import OutgoingPayment
from app.repositories.buying import BuyingRepositories, VendorBillRepository
from app.repositories.money import OutgoingPaymentRepository
from app.repositories.orders import PurchaseOrderRepository
from app.repositories.payments import PaymentLookups
from app.schemas.money import (
    OutgoingPaymentCreate,
    OutgoingPaymentRead,
    OutgoingPaymentTransitionRequest,
    OutgoingPaymentUpdate,
)
from app.schemas.pagination import Page
from app.services.cost_visibility import costs_hidden
from app.services.numbering_service import NumberingService
from app.services.payments.money import convert, fits_minor_unit, fmt, quantum
from app.validators.iso import validate_currency

if TYPE_CHECKING:
    from app.services.vendor_bill_service import VendorBillService

SUBJECT = SubjectType.OUTGOING_PAYMENT.value
SERIES = "outgoing_payment"
# Roles we never pay through this resource (the buyer side, ADR 0122 §3).
BUYER_SIDE = frozenset({PartyRole.CUSTOMER, PartyRole.CONSIGNEE, PartyRole.NOTIFY_PARTY})
# Purchase orders money can be paid against: issued or later, not cancelled.
PAYABLE_ORDERS = frozenset(PurchaseOrderStatus) - {
    PurchaseOrderStatus.DRAFT,
    PurchaseOrderStatus.CANCELLED,
}
# What a recorded payment still takes.
RECORDED_EDITABLE = frozenset({"notes", "bank_reference", "bill_reference"})
_MOVES: dict[OutgoingPaymentStatus, frozenset[OutgoingPaymentTransition]] = {
    OutgoingPaymentStatus.DRAFTED: frozenset(
        {OutgoingPaymentTransition.RECORDED, OutgoingPaymentTransition.CANCELLED}
    ),
    OutgoingPaymentStatus.RECORDED: frozenset({OutgoingPaymentTransition.CANCELLED}),
    OutgoingPaymentStatus.CANCELLED: frozenset(),
}
_FIELDS = (
    "kind",
    "payee_party_id",
    "purchase_order_id",
    "bill_reference",
    "amount",
    "currency",
    "payment_date",
    "method",
    "bank_reference",
    "bank_account_id",
    "bank_charges",
    "converted_amount",
    "converted_currency",
    "fx_rate",
    "fx_rate_date",
    "notes",
    "vendor_bill_id",
)


def _error(
    key: str, error: type[ConflictError | UnprocessableError] = ConflictError, **params: str
) -> Exception:
    return error(copy.MONEY[key].format(**params), details={"code": key})


# Supplier bills a payment may be linked to and recorded against (ADR 0372); the one list, read
# by the link check here and by `VendorBillService.settle`.
PAYABLE_BILL_STATUSES = frozenset({VendorBillStatus.APPROVED, VendorBillStatus.PARTIALLY_PAID})


def bill_not_payable(ref: str, status: str) -> ConflictError:
    """409 `vendor_bill_not_payable`: only approved or partly paid bills take payments."""
    return ConflictError(
        copy.MONEY["vendor_bill_not_payable"].format(
            ref=ref, status=copy.VENDOR_BILL_STATUS_LABELS[status].lower()
        ),
        details={"code": "vendor_bill_not_payable", "status": status},
    )


def _snapshot(p: OutgoingPayment) -> dict[str, Any]:
    out: dict[str, Any] = {}
    for name in _FIELDS:
        value = getattr(p, name)
        if isinstance(value, Decimal):
            # 12.5000 from the database and 12.50 from a request are one amount.
            value = f"{value.normalize():f}"
        elif value is not None and not isinstance(value, str):
            value = str(value)
        out[name] = value
    return out


def transition_allowed(status: OutgoingPaymentStatus, to: OutgoingPaymentTransition) -> bool:
    return to in _MOVES[status]


class OutgoingPaymentService:
    def __init__(
        self,
        ctx: TenantContext,
        repo: OutgoingPaymentRepository,
        purchase_orders: PurchaseOrderRepository,
        lookups: PaymentLookups,
        numbering: NumberingService,
        *,
        costs_visible: bool,
    ) -> None:
        self._ctx = ctx
        self._repo = repo
        self._orders = purchase_orders
        self._l = lookups
        self._numbering = numbering
        self._costs_visible = costs_visible
        # --- #396 supplier bills this payment settles (ADR 0372)
        self._bill_rows = VendorBillRepository(repo.db)
        self._bill_service: VendorBillService | None = None

    def _ensure_visible(self) -> None:
        if not self._costs_visible:
            raise costs_hidden()

    # ================================================================ checks

    def _check_money(self, amount: Decimal | None, currency: str) -> None:
        if not validate_currency(currency, tradable=True).ok:
            raise UnprocessableError(
                copy.PAYMENTS["amount_precision"].format(currency=currency),
                details={"code": "amount_precision"},
            )
        if amount is not None and not fits_minor_unit(amount, currency):
            raise UnprocessableError(
                copy.PAYMENTS["amount_precision"].format(currency=currency),
                details={"code": "amount_precision"},
            )

    async def _validate(self, p: OutgoingPayment) -> None:
        """Every rule a payment's values must meet (create, and each edit of a draft)."""
        self._check_money(p.amount, p.currency)
        self._check_money(p.bank_charges, p.currency)
        conversion = (p.converted_amount, p.converted_currency, p.fx_rate, p.fx_rate_date)
        if any(v is not None for v in conversion):
            if any(v is None for v in conversion):
                raise UnprocessableError(
                    copy.PAYMENTS["fx_incomplete"], details={"code": "fx_incomplete"}
                )
            assert p.converted_currency is not None
            assert p.converted_amount is not None
            assert p.fx_rate is not None
            if p.converted_currency == p.currency:
                raise UnprocessableError(
                    copy.PAYMENTS["fx_same_currency"], details={"code": "fx_same_currency"}
                )
            self._check_money(p.converted_amount, p.converted_currency)
            expected = convert(p.amount, p.fx_rate, p.converted_currency)
            if abs(expected - p.converted_amount) > quantum(p.converted_currency):
                raise UnprocessableError(
                    copy.PAYMENTS["fx_inconsistent"], details={"code": "fx_inconsistent"}
                )
        payee = await self._l.parties.get_live(p.payee_party_id)
        if payee is None:
            raise _error("payee_not_found", UnprocessableError)
        if not {PartyRole(r) for r in payee.roles} - BUYER_SIDE:
            raise _error(
                "payee_role", UnprocessableError, party=payee.display_name or payee.legal_name
            )
        if p.bank_account_id is not None:
            account = await self._l.bank_accounts.get_live(p.bank_account_id)
            if account is None or account.currency not in {p.currency, p.converted_currency}:
                raise UnprocessableError(
                    copy.PAYMENTS["bank_account_invalid"].format(currency=p.currency),
                    details={"code": "bank_account_invalid"},
                )
        if p.purchase_order_id is not None:
            await self._check_order(p)
        if p.vendor_bill_id is not None:
            await self._check_bill(p)

    async def _check_bill(self, p: OutgoingPayment) -> None:
        """The linked bill (ADR 0372): this workspace's (404), approved or partly paid (409),
        from the payee (422) and in the payment's currency (422)."""
        assert p.vendor_bill_id is not None
        bill = await self._bill_rows.get_one(p.vendor_bill_id)
        if bill is None:
            raise NotFoundError(
                copy.MONEY["vendor_bill_not_found"], details={"code": "vendor_bill_not_found"}
            )
        if bill.archived_at is not None or bill.status not in PAYABLE_BILL_STATUSES:
            raise bill_not_payable(bill.ref, bill.status)
        if bill.supplier_id != p.payee_party_id:
            raise UnprocessableError(
                copy.MONEY["vendor_bill_wrong_party"].format(ref=bill.ref),
                details={"code": "vendor_bill_wrong_party"},
            )
        if bill.currency != p.currency:
            raise UnprocessableError(
                copy.MONEY["vendor_bill_currency_mismatch"].format(
                    ref=bill.ref, currency=bill.currency
                ),
                details={"code": "vendor_bill_currency_mismatch", "currency": bill.currency},
            )

    def _bills(self) -> VendorBillService:
        """Settles and reverses the linked bill in this transaction. Built on first use: the
        bill service imports this module."""
        if self._bill_service is None:
            from app.services.vendor_bill_service import VendorBillService

            self._bill_service = VendorBillService(
                self._ctx, BuyingRepositories.on(self._repo.db), self._numbering, costs_visible=True
            )
        return self._bill_service

    async def _settle(self, payment: OutgoingPayment) -> None:
        if payment.vendor_bill_id is not None:
            await self._bills().settle(
                payment.vendor_bill_id,
                amount=payment.amount,
                payment_id=payment.id,
                payment_ref=payment.ref,
            )

    async def _check_order(self, p: OutgoingPayment) -> None:
        assert p.purchase_order_id is not None
        po = await self._orders.get_one(p.purchase_order_id)
        if po is None or po.archived_at is not None:
            raise _error("purchase_order_not_found", UnprocessableError)
        if PurchaseOrderStatus(po.status) not in PAYABLE_ORDERS:
            raise _error("purchase_order_not_issued")
        if po.supplier_id != p.payee_party_id:
            raise _error("payee_not_supplier")
        if po.currency == p.currency and po.total_amount is not None:
            others = await self._repo.committed_for_order(po.id, po.currency, exclude=p.id)
            left = po.total_amount - others
            if p.amount > left:
                raise _error("exceeds_purchase_order", left=fmt(max(left, Decimal(0)), po.currency))

    # ================================================================ writes

    async def create(
        self, data: OutgoingPaymentCreate, *, entity_id: uuid.UUID | None = None
    ) -> OutgoingPaymentRead:
        """`entity_id` puts the payment in that legal entity (#962: a liability that belongs to
        another record's entity); omitted, the database picks the caller's entity."""
        self._ensure_visible()
        values = data.model_dump(exclude={"record"})
        if entity_id is not None:
            values["entity_id"] = entity_id
        payment = OutgoingPayment(
            id=new_id(),
            tenant_id=self._ctx.tenant_id,
            ref="",
            status=OutgoingPaymentStatus.DRAFTED.value,
            created_by=self._ctx.actor_id,
            updated_by=self._ctx.actor_id,
            **{
                **values,
                "kind": data.kind.value,
                "method": data.method.value,
            },
        )
        await self._validate(payment)
        payment.ref = await self._numbering.next(SERIES)
        if data.record:
            payment.status = OutgoingPaymentStatus.RECORDED.value
            payment.recorded_at = clock.now()
            payment.recorded_by = self._ctx.actor_id
        payment = await self._repo.add(payment)
        if data.record:
            await self._settle(payment)
        await self._l.audit.record(
            self._ctx,
            action=AuditAction.CREATE,
            subject_type=SUBJECT,
            subject_id=payment.id,
            summary=f"{copy.OUTGOING_PAYMENT_KIND_LABELS[payment.kind]} {payment.ref} of "
            f"{fmt(payment.amount, payment.currency)} "
            + ("recorded" if data.record else "drafted"),
            changes=changes_between({}, _snapshot(payment)),
        )
        await self._event(payment, "outgoing_payment.drafted")
        if data.record:
            await self._event(payment, "outgoing_payment.recorded")
        return await self.get(payment.id)

    async def update(
        self, outgoing_payment_id: uuid.UUID, data: OutgoingPaymentUpdate, *, expected_version: int
    ) -> OutgoingPaymentRead:
        self._ensure_visible()
        payment = await self._locked(outgoing_payment_id, expected_version)
        sent = data.model_fields_set
        status = OutgoingPaymentStatus(payment.status)
        if status is OutgoingPaymentStatus.RECORDED and sent - RECORDED_EDITABLE:
            raise _error("outgoing_payment_locked")
        before = _snapshot(payment)
        for name in sent:
            value = getattr(data, name)
            if isinstance(value, OutgoingPaymentKind | OutgoingPaymentMethod):
                value = value.value
            setattr(payment, name, value)
        changes = changes_between(before, _snapshot(payment))
        if not changes:
            return await self.get(payment.id)
        if status is OutgoingPaymentStatus.DRAFTED:
            await self._validate(payment)
        payment.version += 1
        payment.updated_by = self._ctx.actor_id
        await self._repo.flush()
        await self._l.audit.record(
            self._ctx,
            action=AuditAction.UPDATE,
            subject_type=SUBJECT,
            subject_id=payment.id,
            summary=f"Payment out {payment.ref} changed",
            changes=changes,
        )
        await self._event(payment, "outgoing_payment.updated", fields=sorted(changes))
        return await self.get(payment.id)

    async def transition(
        self,
        outgoing_payment_id: uuid.UUID,
        data: OutgoingPaymentTransitionRequest,
        *,
        expected_version: int,
    ) -> OutgoingPaymentRead:
        self._ensure_visible()
        payment = await self._locked(outgoing_payment_id, expected_version)
        status = OutgoingPaymentStatus(payment.status)
        if not transition_allowed(status, data.to):
            raise ConflictError(
                copy.MONEY["outgoing_illegal_transition"].format(
                    status=copy.OUTGOING_PAYMENT_STATUS_LABELS[status.value].lower(),
                    to=copy.OUTGOING_PAYMENT_STATUS_LABELS[data.to.value].lower(),
                ),
                details={"code": "illegal_transition", "from": status.value, "to": data.to.value},
            )
        now = clock.now()
        changes: dict[str, Any] = {"status": {"from": status.value, "to": data.to.value}}
        if data.to is OutgoingPaymentTransition.RECORDED:
            # The rules hold when it becomes a fact (a party or order may have changed since).
            await self._validate(payment)
            # Settles the linked bill under its row lock; 409 leaves bill and payment unchanged.
            await self._settle(payment)
            payment.recorded_at = now
            payment.recorded_by = self._ctx.actor_id
            event = "outgoing_payment.recorded"
            summary = f"Payment out {payment.ref} recorded"
        else:
            if status is OutgoingPaymentStatus.RECORDED and payment.vendor_bill_id is not None:
                await self._bills().reverse(
                    payment.vendor_bill_id,
                    amount=payment.amount,
                    payment_id=payment.id,
                    payment_ref=payment.ref,
                )
            payment.cancelled_at = now
            payment.cancel_reason = data.reason
            changes["cancel_reason"] = {"from": None, "to": data.reason}
            event = "outgoing_payment.cancelled"
            summary = f"Payment out {payment.ref} cancelled: {data.reason}"[:300]
        payment.status = data.to.value
        payment.version += 1
        payment.updated_by = self._ctx.actor_id
        await self._repo.flush()
        await self._l.audit.record(
            self._ctx,
            action=AuditAction.UPDATE,
            subject_type=SUBJECT,
            subject_id=payment.id,
            summary=summary,
            changes=changes,
        )
        await self._event(payment, event)
        return await self.get(payment.id)

    async def _locked(
        self, outgoing_payment_id: uuid.UUID, expected_version: int
    ) -> OutgoingPayment:
        payment = await self._repo.get_one(outgoing_payment_id, lock=True)
        if payment is None:
            raise NotFoundError(copy.MONEY["outgoing_payment_not_found"])
        if payment.status == OutgoingPaymentStatus.CANCELLED.value:
            raise _error("outgoing_payment_cancelled")
        ensure_version(expected_version, payment.version)
        return payment

    async def _event(self, payment: OutgoingPayment, type_: str, **extra: Any) -> None:
        # No amounts in events: the activity feed is workspace-wide (ADR 0025 §5).
        await self._l.events.append(
            self._ctx,
            type=type_,
            subject_type=SUBJECT,
            subject_id=payment.id,
            payload={
                "label": copy.PAYMENT_EVENTS[type_],
                "ref": payment.ref,
                "status": payment.status,
                **extra,
            },
        )

    # ================================================================ reads

    async def _reads(self, rows: Sequence[OutgoingPayment]) -> builtins.list[OutgoingPaymentRead]:
        if not rows:
            return []
        names = await self._party_names(list({r.payee_party_id for r in rows}))
        orders = await self._order_refs(
            list({r.purchase_order_id for r in rows if r.purchase_order_id is not None})
        )
        bills = await self._repo.bill_numbers(
            list({r.vendor_bill_id for r in rows if r.vendor_bill_id is not None})
        )
        return [_read(r, names, orders, bills) for r in rows]

    async def _party_names(self, ids: Sequence[uuid.UUID]) -> dict[uuid.UUID, str]:
        return await self._repo.party_names(ids)

    async def _order_refs(self, ids: Sequence[uuid.UUID]) -> dict[uuid.UUID, str]:
        return await self._repo.order_refs(ids)

    async def get(self, outgoing_payment_id: uuid.UUID) -> OutgoingPaymentRead:
        self._ensure_visible()
        payment = await self._repo.get_one(outgoing_payment_id)
        if payment is None:
            raise NotFoundError(copy.MONEY["outgoing_payment_not_found"])
        await self._repo.refresh(payment)
        (read,) = await self._reads([payment])
        return read

    async def list(
        self,
        *,
        statuses: Sequence[OutgoingPaymentStatus] | None,
        kinds: Sequence[OutgoingPaymentKind] | None,
        payee_party_id: uuid.UUID | None,
        purchase_order_id: uuid.UUID | None,
        currency: str | None,
        cursor: str | None,
        limit: int | None,
    ) -> Page[OutgoingPaymentRead]:
        self._ensure_visible()
        rows, next_cursor = await self._repo.search(
            statuses=[s.value for s in statuses] if statuses else None,
            kinds=[k.value for k in kinds] if kinds else None,
            payee_party_id=payee_party_id,
            purchase_order_id=purchase_order_id,
            currency=currency,
            cursor=cursor,
            limit=limit,
        )
        return Page(items=await self._reads(rows), next_cursor=next_cursor)


def _read(
    p: OutgoingPayment,
    names: dict[uuid.UUID, str],
    orders: dict[uuid.UUID, str],
    bills: dict[uuid.UUID, str],
) -> OutgoingPaymentRead:
    return OutgoingPaymentRead(
        id=p.id,
        ref=p.ref,
        kind=OutgoingPaymentKind(p.kind),
        kind_label=copy.OUTGOING_PAYMENT_KIND_LABELS[p.kind],
        status=OutgoingPaymentStatus(p.status),
        status_label=copy.OUTGOING_PAYMENT_STATUS_LABELS[p.status],
        payee_party_id=p.payee_party_id,
        payee_name=names.get(p.payee_party_id),
        purchase_order_id=p.purchase_order_id,
        purchase_order_ref=orders.get(p.purchase_order_id) if p.purchase_order_id else None,
        bill_reference=p.bill_reference,
        amount=p.amount,
        currency=p.currency,
        payment_date=p.payment_date,
        method=OutgoingPaymentMethod(p.method),
        method_label=copy.OUTGOING_PAYMENT_METHOD_LABELS[p.method],
        bank_reference=p.bank_reference,
        bank_account_id=p.bank_account_id,
        bank_charges=p.bank_charges,
        converted_amount=p.converted_amount,
        converted_currency=p.converted_currency,
        fx_rate=p.fx_rate,
        fx_rate_date=p.fx_rate_date,
        notes=p.notes,
        recorded_at=p.recorded_at,
        recorded_by=p.recorded_by,
        cancelled_at=p.cancelled_at,
        cancel_reason=p.cancel_reason,
        created_at=p.created_at,
        version=p.version,
        vendor_bill_id=p.vendor_bill_id,
        vendor_bill_number=bills.get(p.vendor_bill_id) if p.vendor_bill_id else None,
    )

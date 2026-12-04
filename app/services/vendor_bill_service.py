"""Supplier bills matched to purchase orders and goods receipts (CST-01/02, PO-02; ADR 0141).

A bill is what we pay a supplier: roles that may not see costs get 403 `costs_hidden` on every
read (ADR 0025). Matching (`app/services/buying/matching.py`, pure) runs on every write, on
`/match`, and for draft bills whenever a receipt of their purchase order is posted or reversed.

Concurrency: every write takes the purchase order's row lock first, so two bills of one order are
never matched against each other's half-written quantities.

Service bills (ADR 0370) have no purchase order and are never matched: their lines carry a cost
category and are charged (allocated) to shipments and sales orders. They share the numbering, the
statuses and the payables fields with goods bills.
"""

from __future__ import annotations

import builtins
import re
import uuid
from datetime import date
from decimal import Decimal
from typing import NamedTuple

from app.core import clock, copy
from app.core.buying_constants import (
    SERVICE_LINE_UNIT,
    BillAllocationSubject,
    CostCategory,
    MatchStatus,
    MatchType,
    VendorBillKind,
    VendorBillStatus,
    VendorBillTransition,
)
from app.core.constants import AuditAction, PartyRole
from app.core.diff import changes_between
from app.core.exceptions import ConflictError, NotFoundError, UnprocessableError
from app.core.http import ensure_version, parse_if_match
from app.core.order_constants import PurchaseOrderStatus
from app.models.buying import VendorBill, VendorBillAllocation, VendorBillLine
from app.models.orders import PurchaseOrder, PurchaseOrderLine
from app.repositories.buying import BillFilters
from app.repositories.money import OutgoingPaymentRepository
from app.schemas.buying import (
    AllocationIn,
    AllocationsPut,
    MatchIssueRead,
    ServiceBillCreate,
    ServiceBillLineIn,
    VendorBillAllocationRead,
    VendorBillCreate,
    VendorBillDetail,
    VendorBillLineIn,
    VendorBillLineRead,
    VendorBillRead,
    VendorBillTransitionIn,
    VendorBillUpdate,
)
from app.schemas.pagination import Page
from app.services.buying.matching import (
    BillLineFacts,
    ChargesFacts,
    OrderLineFacts,
    Tolerances,
    match_bill,
)
from app.services.buying.quantities import QuantityError, convert_exact
from app.services.buying.support import VENDOR_BILL, BuyingBase, ids
from app.services.cost_visibility import costs_hidden
from app.services.outgoing_payment_service import (
    BUYER_SIDE,
    PAYABLE_BILL_STATUSES,
    bill_not_payable,
)
from app.services.payments.money import fmt as fmt_money
from app.services.pricing import round_money
from app.validators.iso import minor_units, validate_currency

# Bills are recorded against an issued purchase order that wasn't cancelled.
NOT_BILLABLE = frozenset({PurchaseOrderStatus.DRAFT.value, PurchaseOrderStatus.CANCELLED.value})
CHARGE_FIELDS = ("freight_amount", "other_charges_amount", "tax_amount", "stated_total_amount")
# What PATCH may change on a service bill: its header (lines are fixed, ADR 0370).
SERVICE_HEADER_FIELDS = frozenset({"supplier_bill_number", "bill_date", "due_date", "notes"})


def bill_key(number: str) -> str:
    """What the duplicate check compares: upper case, no spaces."""
    return re.sub(r"\s+", "", number).upper()


def _net_price(line: PurchaseOrderLine) -> Decimal | None:
    if line.unit_price is None:
        return None
    return line.unit_price * (Decimal(100) - line.discount_pct) / Decimal(100)


def _digits(currency: str) -> int:
    found = minor_units(currency)
    return 2 if found is None else found


# ---------------------------------------------------------------- service-bill amounts (ADR 0370)


def service_line_amounts(
    n: int, line: ServiceBillLineIn, currency: str
) -> tuple[Decimal, str, Decimal, Decimal]:
    """(quantity, unit, unit price, amount) of service line `n`. A typed amount is a printed
    amount: it must fit the currency's minor unit exactly (ADR 0023); quantity x unit price is
    rounded once, half up."""
    if line.amount is not None:
        _exact(n, line.amount, currency)
        return Decimal(1), SERVICE_LINE_UNIT, line.amount, line.amount
    assert line.quantity is not None
    assert line.unit is not None
    assert line.unit_price is not None
    return (
        line.quantity,
        line.unit,
        line.unit_price,
        round_money(line.quantity * line.unit_price, currency),
    )


def _exact(n: int, amount: Decimal, currency: str) -> Decimal:
    if round_money(amount, currency) != amount:
        raise UnprocessableError(
            copy.BUYING_SERVICE["amount_too_precise"].format(
                n=n, currency=currency, digits=_digits(currency)
            ),
            details={"code": "too_precise", "line": n},
        )
    return amount


def allocation_amounts(
    n: int, line_amount: Decimal, allocations: builtins.list[AllocationIn], currency: str
) -> builtins.list[Decimal]:
    """Each allocation rounded once to the currency's minor unit; together never more than the
    line's amount (its tax is never allocated). 422 `allocation_exceeds_line` otherwise."""
    rounded = [round_money(a.amount, currency) for a in allocations]
    if any(r <= 0 for r in rounded):
        raise UnprocessableError(
            copy.BUYING_SERVICE["allocation_zero"].format(n=n, currency=currency),
            details={"code": "allocation_zero", "line": n},
        )
    total = sum(rounded, Decimal(0))
    if total > line_amount:
        raise UnprocessableError(
            copy.BUYING_SERVICE["allocation_exceeds_line"].format(
                n=n, allocated=format(total, "f"), amount=format(line_amount, "f")
            ),
            details={
                "code": "allocation_exceeds_line",
                "line": n,
                "allocated": format(total, "f"),
                "line_amount": format(line_amount, "f"),
            },
        )
    subjects = [(a.subject_type, a.shipment_id or a.sales_order_id) for a in allocations]
    if len(set(subjects)) != len(subjects):
        raise UnprocessableError(
            copy.BUYING_SERVICE["allocation_duplicate"].format(n=n),
            details={"code": "allocation_duplicate", "line": n},
        )
    return rounded


def _service_fields(fields: set[str] | frozenset[str]) -> UnprocessableError:
    return UnprocessableError(
        copy.BUYING_SERVICE["service_bill_fields"].format(
            kind=copy.VENDOR_BILL_KIND_LABELS[VendorBillKind.SERVICE.value].lower(),
            fields=", ".join(sorted(fields)),
        ),
        details={
            "code": "service_bill_fields",
            "kind": VendorBillKind.SERVICE.value,
            "fields": sorted(fields),
        },
    )


# ---------------------------------------------------------------- settlement (#396, ADR 0372)

# Bills a recorded payment can be taken off again (cancelling it reverses the settlement).
SETTLED_BILL_STATUSES = frozenset({VendorBillStatus.PARTIALLY_PAID, VendorBillStatus.PAID})


class Settlement(NamedTuple):
    settled: Decimal
    outstanding: Decimal
    status: VendorBillStatus


def settled_status(total: Decimal, settled: Decimal) -> VendorBillStatus:
    """An approved bill's status from what is settled: nothing -> approved, all -> paid."""
    if settled <= 0:
        return VendorBillStatus.APPROVED
    if settled >= total:
        return VendorBillStatus.PAID
    return VendorBillStatus.PARTIALLY_PAID


def apply_payment(total: Decimal, settled: Decimal, amount: Decimal) -> Settlement:
    """The bill after a payment of `amount` is recorded (`amount` > 0) or cancelled (< 0).
    Exact Decimal arithmetic; the caller checks the amount against the outstanding first."""
    after = settled + amount
    if after < 0 or after > total:
        raise ValueError(f"settled amount {after} outside 0..{total}")
    return Settlement(after, total - after, settled_status(total, after))


class VendorBillService(BuyingBase):
    # ------------------------------------------------------------ reads

    def _ensure_visible(self) -> None:
        """A bill shows what we pay a supplier (ADR 0025, 0141 §6)."""
        if not self._costs_visible:
            raise costs_hidden()

    async def list(
        self,
        *,
        purchase_order_id: uuid.UUID | None = None,
        supplier_id: uuid.UUID | None = None,
        statuses: builtins.list[VendorBillStatus] | None = None,
        match_statuses: builtins.list[MatchStatus] | None = None,
        due_by: date | None = None,
        q: str | None = None,
        include_archived: bool = False,
        cursor: str | None = None,
        limit: int | None = None,
        kind: VendorBillKind | None = None,
        shipment_id: uuid.UUID | None = None,
        sales_order_id: uuid.UUID | None = None,
        cost_category: CostCategory | None = None,
    ) -> Page[VendorBillRead]:
        self._ensure_visible()
        rows, next_cursor = await self._r.bills.search(
            BillFilters(
                purchase_order_id=purchase_order_id,
                supplier_id=supplier_id,
                statuses=tuple(s.value for s in statuses) if statuses else None,
                match_statuses=tuple(s.value for s in match_statuses) if match_statuses else None,
                due_by=due_by,
                q=q,
                include_archived=include_archived,
                kind=kind.value if kind is not None else None,
                shipment_id=shipment_id,
                sales_order_id=sales_order_id,
                cost_category=cost_category.value if cost_category is not None else None,
            ),
            cursor=cursor,
            limit=limit,
        )
        return Page(items=await self._reads(rows), next_cursor=next_cursor)

    async def get(self, vendor_bill_id: uuid.UUID) -> VendorBillDetail:
        self._ensure_visible()
        return await self._detail(await self._require(vendor_bill_id))

    # ------------------------------------------------------------ writes

    async def create(self, data: VendorBillCreate | ServiceBillCreate) -> VendorBillDetail:
        self._ensure_visible()
        if isinstance(data, ServiceBillCreate):
            return await self._create_service(data)
        po = await self._billable_po(data.purchase_order_id)
        if data.currency is not None and data.currency != po.currency:
            raise UnprocessableError(
                copy.BUYING["currency_mismatch"].format(currency=po.currency),
                details={"code": "currency_mismatch", "currency": po.currency},
            )
        key = bill_key(data.supplier_bill_number)
        await self._ensure_unique(
            po.supplier_id, key, exclude=None, number=data.supplier_bill_number
        )
        settings = await self._settings()
        charges = self._charges(po.currency, data.model_dump(include=set(CHARGE_FIELDS)))
        bill = VendorBill(
            tenant_id=self._ctx.tenant_id,
            ref=await self._numbering.next("vendor_bill", entity_id=po.entity_id),
            status=VendorBillStatus.DRAFT.value,
            supplier_id=po.supplier_id,
            purchase_order_id=po.id,
            supplier_bill_number=data.supplier_bill_number,
            supplier_bill_key=key,
            bill_date=data.bill_date,
            due_date=data.due_date,
            currency=po.currency,
            match_type=(data.match_type or MatchType(settings.default_match_type)).value,
            match_status=MatchStatus.MATCHED.value,
            match_issues=[],
            matched_at=clock.now(),
            subtotal_amount=Decimal(0),
            freight_amount=charges["freight_amount"] or Decimal(0),
            other_charges_amount=charges["other_charges_amount"] or Decimal(0),
            tax_amount=charges["tax_amount"] or Decimal(0),
            total_amount=Decimal(0),
            stated_total_amount=charges["stated_total_amount"],
            settled_amount=Decimal(0),
            outstanding_amount=Decimal(0),
            notes=data.notes,
            created_by=self._ctx.actor_id,
            updated_by=self._ctx.actor_id,
        )
        po_lines = await self._po_lines(po)
        lines = await self._build_lines(bill, po, po_lines, data.lines)
        self._total(bill, lines)
        bill = await self._r.bills.add(bill)
        for ln in lines:
            ln.vendor_bill_id = bill.id
        lines = await self._r.bill_lines.replace(bill.id, lines)
        await self._match(bill, po, po_lines, lines)
        await self._log(
            action=AuditAction.CREATE,
            subject_type=VENDOR_BILL,
            subject_id=bill.id,
            summary=copy.BUYING["bill_created"].format(
                ref=bill.ref,
                number=bill.supplier_bill_number,
                status=copy.MATCH_STATUS_LABELS[bill.match_status],
            ),
            event="vendor_bill.created",
            # Events never carry amounts (the activity feed is workspace-wide, ADR 0025).
            payload={
                "ref": bill.ref,
                "purchase_order_id": str(po.id),
                "match_status": bill.match_status,
            },
            changes={
                "total_amount": {"from": None, "to": format(bill.total_amount, "f")},
                "match_status": {"from": None, "to": bill.match_status},
            },
        )
        await self._r.bills.flush()
        await self._r.bills.refresh(bill)
        return await self._detail(bill)

    async def update(
        self, vendor_bill_id: uuid.UUID, data: VendorBillUpdate, *, expected_version: int
    ) -> VendorBillDetail:
        self._ensure_visible()
        found = await self._require(vendor_bill_id)
        if found.kind == VendorBillKind.SERVICE.value:
            return await self._update_service(vendor_bill_id, data, expected_version)
        po = await self._lock_po(found)
        bill = await self._require(vendor_bill_id, lock=True)
        self._ensure_draft(bill)
        ensure_version(expected_version, bill.version)
        before = self._snapshot(bill)
        fields = data.model_fields_set
        if "supplier_bill_number" in fields and data.supplier_bill_number is not None:
            key = bill_key(data.supplier_bill_number)
            await self._ensure_unique(
                bill.supplier_id, key, exclude=bill.id, number=data.supplier_bill_number
            )
            bill.supplier_bill_number = data.supplier_bill_number
            bill.supplier_bill_key = key
        if "bill_date" in fields and data.bill_date is not None:
            bill.bill_date = data.bill_date
        if "due_date" in fields:
            bill.due_date = data.due_date
        if bill.due_date is not None and bill.due_date < bill.bill_date:
            raise UnprocessableError(
                "The due date can't be before the bill date.", details={"code": "due_date"}
            )
        if "match_type" in fields and data.match_type is not None:
            bill.match_type = data.match_type.value
        if "notes" in fields:
            bill.notes = data.notes
        charges = self._charges(bill.currency, data.model_dump(include=set(CHARGE_FIELDS) & fields))
        for name, value in charges.items():
            if name == "stated_total_amount":
                bill.stated_total_amount = value
            else:
                setattr(bill, name, value if value is not None else Decimal(0))
        po_lines = await self._po_lines(po)
        lines = await self._r.bill_lines.for_bill(bill.id)
        if data.lines is not None:
            lines = await self._r.bill_lines.replace(
                bill.id, await self._build_lines(bill, po, po_lines, data.lines)
            )
        self._total(bill, lines)
        await self._match(bill, po, po_lines, lines)
        self._touch(bill)
        await self._r.bills.flush()
        diff = changes_between(before, self._snapshot(bill))
        if data.lines is not None:
            diff["lines"] = {"changed": True}
        await self._log(
            action=AuditAction.UPDATE,
            subject_type=VENDOR_BILL,
            subject_id=bill.id,
            summary=copy.BUYING["bill_updated"].format(
                ref=bill.ref, status=copy.MATCH_STATUS_LABELS[bill.match_status]
            ),
            event="vendor_bill.updated",
            payload={"ref": bill.ref, "fields": sorted(diff), "match_status": bill.match_status},
            changes=diff,
        )
        await self._r.bills.refresh(bill)
        return await self._detail(bill)

    async def archive(self, vendor_bill_id: uuid.UUID, *, expected_version: int | None) -> None:
        """A draft is archived (ADR 0074); an approved bill is cancelled with a reason."""
        self._ensure_visible()
        bill = await self._require(vendor_bill_id, lock=True)
        if bill.archived_at is not None:
            raise ConflictError(
                copy.RECORDS["subject_archived"], details={"code": "subject_archived"}
            )
        await self._ensure_no_payments(bill)
        if bill.status != VendorBillStatus.DRAFT.value:
            raise ConflictError(
                copy.SALES["not_a_draft"].format(kind="supplier bill"),
                details={"code": "not_a_draft", "status": bill.status},
            )
        ensure_version(
            expected_version if expected_version is not None else parse_if_match(None),
            bill.version,
        )
        bill.archived_at = clock.now()
        self._touch(bill)
        await self._log(
            action=AuditAction.ARCHIVE,
            subject_type=VENDOR_BILL,
            subject_id=bill.id,
            summary=f"Archived supplier bill {bill.ref}",
            event="vendor_bill.archived",
            payload={"ref": bill.ref},
            changes={"archived_at": {"from": None, "to": bill.archived_at.isoformat()}},
        )

    async def match(
        self, vendor_bill_id: uuid.UUID, *, expected_version: int | None
    ) -> VendorBillDetail:
        """Match again (after receipts changed, or the tolerances)."""
        self._ensure_visible()
        found = await self._require(vendor_bill_id)
        if found.kind == VendorBillKind.SERVICE.value:
            # Nothing to match: a service bill has no purchase order (ADR 0370).
            raise _service_fields({"match"})
        po = await self._lock_po(found)
        bill = await self._require(vendor_bill_id, lock=True)
        self._ensure_live(bill)
        if expected_version is not None:
            ensure_version(expected_version, bill.version)
        before = bill.match_status
        await self._match(
            bill, po, await self._po_lines(po), await self._r.bill_lines.for_bill(bill.id)
        )
        self._touch(bill)
        await self._log(
            action=AuditAction.UPDATE,
            subject_type=VENDOR_BILL,
            subject_id=bill.id,
            summary=copy.BUYING["bill_matched"].format(
                ref=bill.ref, status=copy.MATCH_STATUS_LABELS[bill.match_status]
            ),
            event="vendor_bill.matched",
            payload={"ref": bill.ref, "match_status": bill.match_status},
            changes={"match_status": {"from": before, "to": bill.match_status}},
        )
        await self._r.bills.flush()
        await self._r.bills.refresh(bill)
        return await self._detail(bill)

    async def transition(
        self,
        vendor_bill_id: uuid.UUID,
        data: VendorBillTransitionIn,
        *,
        expected_version: int | None,
    ) -> VendorBillDetail:
        self._ensure_visible()
        found = await self._require(vendor_bill_id)
        # Service bills have no purchase order to lock or match (ADR 0370).
        po = await self._lock_po(found) if found.kind == VendorBillKind.GOODS.value else None
        bill = await self._require(vendor_bill_id, lock=True)
        self._ensure_live(bill)
        if data.to is VendorBillTransition.CANCELLED:
            # Status before version: a bill with recorded payments is never cancelled (ADR 0372).
            await self._ensure_no_payments(bill)
        if expected_version is not None:
            ensure_version(expected_version, bill.version)
        current = VendorBillStatus(bill.status)
        target = data.to
        changes: dict[str, object] = {"status": {"from": current.value, "to": target.value}}
        if target is VendorBillTransition.APPROVED:
            self._expect(current, {VendorBillStatus.DRAFT}, target)
            if po is not None:
                # Approve against today's facts: match again first.
                await self._match(
                    bill, po, await self._po_lines(po), await self._r.bill_lines.for_bill(bill.id)
                )
            if bill.match_status == MatchStatus.MISMATCH.value and data.reason is None:
                raise ConflictError(
                    copy.BUYING["bill_mismatch"],
                    details={
                        "code": "bill_mismatch",
                        "issues": await self._all_issue_codes(bill),
                    },
                )
            bill.status = VendorBillStatus.APPROVED.value
            bill.approved_at = clock.now()
            bill.approved_by = self._ctx.actor_id
            bill.approval_note = data.reason
            changes["match_status"] = {"from": bill.match_status, "to": bill.match_status}
            if data.reason is not None:
                changes["approval_note"] = {"from": None, "to": data.reason}
        elif target is VendorBillTransition.DRAFT:
            self._expect(current, {VendorBillStatus.APPROVED}, target)
            self._need_reason(data.reason)
            self._ensure_unsettled(bill)
            bill.status = VendorBillStatus.DRAFT.value
            bill.approved_at = None
            bill.approved_by = None
            bill.approval_note = None
            bill.status_reason = data.reason
        else:
            self._expect(current, {VendorBillStatus.DRAFT, VendorBillStatus.APPROVED}, target)
            self._need_reason(data.reason)
            self._ensure_unsettled(bill)
            bill.status = VendorBillStatus.CANCELLED.value
            bill.status_reason = data.reason
        self._touch(bill)
        await self._log(
            action=AuditAction.APPROVE
            if target is VendorBillTransition.APPROVED
            else AuditAction.UPDATE,
            subject_type=VENDOR_BILL,
            subject_id=bill.id,
            summary=copy.BUYING["bill_moved"].format(
                ref=bill.ref, from_=current.value, to=target.value
            ),
            event=f"vendor_bill.{target.value}",
            payload={
                "ref": bill.ref,
                "from": current.value,
                "to": target.value,
                "reason": data.reason,
                "match_status": bill.match_status,
            },
            changes=changes,
        )
        await self._r.bills.flush()
        await self._r.bills.refresh(bill)
        return await self._detail(bill)

    # ------------------------------------------------------------ settlement (#396, ADR 0372)

    async def settle(
        self,
        vendor_bill_id: uuid.UUID,
        *,
        amount: Decimal,
        payment_id: uuid.UUID,
        payment_ref: str,
    ) -> None:
        """A linked payment was recorded: settle `amount` (bill currency) under the bill's row
        lock. 409 `vendor_bill_not_payable` / `payment_exceeds_outstanding`; nothing changes then.
        """
        bill = await self._lock_bill(vendor_bill_id)
        if bill.archived_at is not None or bill.status not in PAYABLE_BILL_STATUSES:
            raise bill_not_payable(bill.ref, bill.status)
        if amount > bill.outstanding_amount:
            raise ConflictError(
                copy.MONEY["payment_exceeds_outstanding"].format(
                    ref=bill.ref, left=fmt_money(bill.outstanding_amount, bill.currency)
                ),
                details={"code": "payment_exceeds_outstanding"},
            )
        await self._apply(
            bill,
            amount,
            payment_id=payment_id,
            payment_ref=payment_ref,
            event="vendor_bill.settled",
            summary="bill_settled_by",
        )

    async def reverse(
        self,
        vendor_bill_id: uuid.UUID,
        *,
        amount: Decimal,
        payment_id: uuid.UUID,
        payment_ref: str,
    ) -> None:
        """A recorded linked payment was cancelled: take its `amount` off the bill again
        (paid -> partially paid -> approved), under the bill's row lock. 409
        `vendor_bill_settlement_mismatch` if the bill doesn't hold that much settled (never, while
        the cancel/archive guard holds): a coded refusal instead of breaking the bill's CHECKs."""
        bill = await self._lock_bill(vendor_bill_id)
        if bill.status not in SETTLED_BILL_STATUSES or amount > bill.settled_amount:
            raise ConflictError(
                copy.MONEY["vendor_bill_settlement_mismatch"].format(ref=bill.ref),
                details={"code": "vendor_bill_settlement_mismatch", "status": bill.status},
            )
        await self._apply(
            bill,
            -amount,
            payment_id=payment_id,
            payment_ref=payment_ref,
            event="vendor_bill.settlement_reversed",
            summary="bill_settlement_reversed",
        )

    async def _lock_bill(self, vendor_bill_id: uuid.UUID) -> VendorBill:
        bill = await self._r.bills.get_for_update(vendor_bill_id)
        if bill is None:
            raise NotFoundError(
                copy.MONEY["vendor_bill_not_found"],
                details={"code": "vendor_bill_not_found"},
                context={"vendor_bill_id": str(vendor_bill_id)},
            )
        # The row may sit in the session from an earlier unlocked read: read it again under the
        # lock so a payment recorded meanwhile is counted.
        await self._r.bills.refresh(bill)
        return bill

    async def _apply(
        self,
        bill: VendorBill,
        amount: Decimal,
        *,
        payment_id: uuid.UUID,
        payment_ref: str,
        event: str,
        summary: str,
    ) -> None:
        before = (bill.settled_amount, bill.outstanding_amount, bill.status)
        after = apply_payment(bill.total_amount, bill.settled_amount, amount)
        bill.status = after.status.value
        bill.settled_amount = after.settled
        bill.outstanding_amount = after.outstanding
        self._touch(bill)
        await self._log(
            action=AuditAction.UPDATE,
            subject_type=VENDOR_BILL,
            subject_id=bill.id,
            summary=copy.BUYING[summary].format(
                ref=bill.ref,
                amount=fmt_money(abs(amount), bill.currency),
                payment=payment_ref,
                outstanding=fmt_money(after.outstanding, bill.currency),
            ),
            event=event,
            # No amounts in events: the activity feed is workspace-wide (ADR 0025 §5).
            payload={
                "ref": bill.ref,
                "payment_id": str(payment_id),
                "payment_ref": payment_ref,
                "from": before[2],
                "status": bill.status,
            },
            changes={
                "settled_amount": {
                    "from": format(before[0], "f"),
                    "to": format(after.settled, "f"),
                },
                "outstanding_amount": {
                    "from": format(before[1], "f"),
                    "to": format(after.outstanding, "f"),
                },
                "status": {"from": before[2], "to": bill.status},
            },
        )
        await self._r.bills.flush()

    async def _ensure_no_payments(self, bill: VendorBill) -> None:
        """409 `vendor_bill_has_payments` while a recorded payment settles the bill."""
        if await OutgoingPaymentRepository(self._r.bills.db).recorded_for_bill(bill.id):
            raise ConflictError(
                copy.BUYING["vendor_bill_has_payments"].format(ref=bill.ref),
                details={"code": "vendor_bill_has_payments"},
            )

    async def rematch_drafts(self, po: PurchaseOrder) -> None:
        """Receipts of `po` changed: match its draft bills again (the caller holds the PO lock).
        Approved bills keep the match they were approved on."""
        bills = await self._r.bills.live_for_purchase_order(
            po.id, statuses=[VendorBillStatus.DRAFT.value]
        )
        if not bills:
            return
        po_lines = await self._po_lines(po)
        for bill in bills:
            before = bill.match_status
            await self._match(bill, po, po_lines, await self._r.bill_lines.for_bill(bill.id))
            if bill.match_status != before:
                await self._r.events.append(
                    self._ctx,
                    type="vendor_bill.matched",
                    subject_type=VENDOR_BILL,
                    subject_id=bill.id,
                    payload={"ref": bill.ref, "from": before, "to": bill.match_status},
                )

    # ------------------------------------------------------------ matching

    async def _match(
        self,
        bill: VendorBill,
        po: PurchaseOrder,
        po_lines: dict[uuid.UUID, PurchaseOrderLine],
        lines: builtins.list[VendorBillLine],
    ) -> None:
        settings = await self._settings()
        elsewhere = await self._r.bill_lines.billed_elsewhere(list(po_lines), exclude=bill.id)
        charges_elsewhere = await self._r.bills.charges_elsewhere(po.id, exclude=bill.id)
        orders = {
            pid: OrderLineFacts(
                po_line_id=pid,
                line_no=pol.line_no,
                unit=pol.unit,
                ordered=pol.quantity,
                accepted=pol.accepted_qty,
                net_unit_price=_net_price(pol),
                billed_elsewhere=elsewhere.get(pid, Decimal(0)),
            )
            for pid, pol in po_lines.items()
        }
        result = match_bill(
            match_type=MatchType(bill.match_type),
            currency=bill.currency,
            lines=[
                BillLineFacts(
                    line_no=ln.line_no,
                    po_line_id=_po_line_id(ln),
                    quantity=ln.po_quantity,
                    line_amount=ln.line_amount,
                    unit=ln.unit,
                )
                for ln in lines
            ],
            order_lines=orders,
            charges=ChargesFacts(
                this_bill=bill.freight_amount + bill.other_charges_amount,
                elsewhere=charges_elsewhere,
                on_order=(po.freight_amount or Decimal(0)) + (po.insurance_total or Decimal(0)),
            ),
            computed_total=bill.total_amount,
            stated_total=bill.stated_total_amount,
            tolerances=Tolerances(
                quantity_pct=settings.quantity_tolerance_pct,
                price_pct=settings.price_tolerance_pct,
                amount_pct=settings.amount_tolerance_pct,
            ),
        )
        bill.match_status = result.status.value
        bill.match_issues = [i.as_json() for i in result.issues]
        bill.matched_at = clock.now()
        for ln, lm in zip(lines, result.lines, strict=True):
            ln.match_status = lm.status.value
            ln.match_issues = [i.as_json() for i in lm.issues]
            ln.expected_amount = lm.expected_amount
        await self._r.bill_lines.flush()

    async def _all_issue_codes(self, bill: VendorBill) -> builtins.list[str]:
        codes = [str(i["code"]) for i in bill.match_issues if i.get("severity") == "mismatch"]
        for ln in await self._r.bill_lines.for_bill(bill.id):
            codes.extend(str(i["code"]) for i in ln.match_issues if i.get("severity") == "mismatch")
        return sorted(set(codes))

    # ------------------------------------------------------------ helpers

    async def _billable_po(self, purchase_order_id: uuid.UUID) -> PurchaseOrder:
        po = await self._r.lookups.purchase_order(purchase_order_id, lock=True)
        if po is None or po.archived_at is not None:
            raise UnprocessableError(copy.BUYING["po_not_found"], details={"code": "po_not_found"})
        if po.status in NOT_BILLABLE:
            raise ConflictError(
                copy.BUYING["po_not_billable"],
                details={"code": "po_not_billable", "status": po.status},
            )
        return po

    async def _lock_po(self, bill: VendorBill) -> PurchaseOrder:
        assert bill.purchase_order_id is not None  # goods bills only (CHECK goods_has_order)
        po = await self._r.lookups.purchase_order(bill.purchase_order_id, lock=True)
        assert po is not None  # a bill's purchase order is never deleted (FK RESTRICT)
        return po

    async def _po_lines(self, po: PurchaseOrder) -> dict[uuid.UUID, PurchaseOrderLine]:
        return {ln.id: ln for ln in await self._r.lookups.purchase_order_lines(po.id)}

    async def _ensure_unique(
        self, supplier_id: uuid.UUID, key: str, *, exclude: uuid.UUID | None, number: str
    ) -> None:
        dup = await self._r.bills.duplicate(supplier_id, key, exclude=exclude)
        if dup is not None:
            raise ConflictError(
                copy.BUYING["duplicate_bill"].format(number=number, ref=dup.ref),
                details={"code": "duplicate_bill", "ref": dup.ref},
            )

    def _charges(
        self, currency: str, values: dict[str, Decimal | None]
    ) -> dict[str, Decimal | None]:
        """Charges and the stated total are printed amounts: they fit the currency's minor
        unit exactly (ADR 0023)."""
        for name, value in values.items():
            if value is not None and round_money(value, currency) != value:
                raise UnprocessableError(
                    copy.BUYING["amount_too_precise"].format(
                        field=name, currency=currency, digits=_digits(currency)
                    ),
                    details={"code": "too_precise", "field": name},
                )
        return dict(values)

    async def _build_lines(
        self,
        bill: VendorBill,
        po: PurchaseOrder,
        po_lines: dict[uuid.UUID, PurchaseOrderLine],
        data: builtins.list[VendorBillLineIn],
    ) -> builtins.list[VendorBillLine]:
        products = await self._r.lookups.products(ids(pl.product_id for pl in po_lines.values()))
        converters = await self._converters(products)
        out: list[VendorBillLine] = []
        for n, ln in enumerate(data, start=1):
            pol = po_lines.get(ln.purchase_order_line_id)
            if pol is None:
                raise UnprocessableError(
                    copy.BUYING["bill_line_not_found"].format(n=n),
                    details={"code": "bill_line_not_found", "line": n},
                )
            unit = ln.unit or pol.unit
            try:
                po_qty: Decimal | None = convert_exact(
                    ln.quantity, unit, pol.unit, converters[pol.product_id]
                )
            except QuantityError:
                # Not refused: the match flags it so a person sees the line as it was billed.
                po_qty = None
            amount = round_money(ln.quantity * ln.unit_price, po.currency)
            out.append(
                VendorBillLine(
                    tenant_id=self._ctx.tenant_id,
                    vendor_bill_id=bill.id,
                    line_no=n,
                    purchase_order_line_id=pol.id,
                    product_id=pol.product_id,
                    description=ln.description or pol.description,
                    quantity=ln.quantity,
                    unit=unit,
                    unit_price=ln.unit_price,
                    line_amount=amount,
                    po_quantity=po_qty,
                    match_status=MatchStatus.MATCHED.value,
                    match_issues=[],
                )
            )
        return out

    @staticmethod
    def _total(bill: VendorBill, lines: builtins.list[VendorBillLine]) -> None:
        bill.subtotal_amount = sum((ln.line_amount for ln in lines), Decimal(0))
        bill.total_amount = (
            bill.subtotal_amount + bill.freight_amount + bill.other_charges_amount + bill.tax_amount
        )
        bill.outstanding_amount = bill.total_amount - bill.settled_amount

    @staticmethod
    def _snapshot(bill: VendorBill) -> dict[str, object]:
        return {
            "supplier_bill_number": bill.supplier_bill_number,
            "bill_date": bill.bill_date.isoformat(),
            "due_date": bill.due_date.isoformat() if bill.due_date else None,
            "match_type": bill.match_type,
            "match_status": bill.match_status,
            "freight_amount": format(bill.freight_amount, "f"),
            "other_charges_amount": format(bill.other_charges_amount, "f"),
            "tax_amount": format(bill.tax_amount, "f"),
            "stated_total_amount": format(bill.stated_total_amount, "f")
            if bill.stated_total_amount is not None
            else None,
            "total_amount": format(bill.total_amount, "f"),
            "notes": bill.notes,
        }

    @staticmethod
    def _ensure_live(bill: VendorBill) -> None:
        if bill.archived_at is not None:
            raise ConflictError(
                copy.RECORDS["subject_archived"], details={"code": "subject_archived"}
            )
        if bill.status == VendorBillStatus.CANCELLED.value:
            raise ConflictError(copy.BUYING["bill_cancelled"], details={"code": "bill_cancelled"})

    def _ensure_draft(self, bill: VendorBill) -> None:
        self._ensure_live(bill)
        if bill.status != VendorBillStatus.DRAFT.value:
            raise ConflictError(
                copy.BUYING["bill_not_draft"],
                details={"code": "bill_not_draft", "status": bill.status},
            )

    @staticmethod
    def _expect(
        current: VendorBillStatus, allowed: set[VendorBillStatus], to: VendorBillTransition
    ) -> None:
        if current not in allowed:
            raise ConflictError(
                copy.BUYING["bill_transition"].format(
                    status=copy.VENDOR_BILL_STATUS_LABELS[current.value].lower(), to=to.value
                ),
                details={"code": "illegal_transition", "from": current.value, "to": to.value},
            )

    @staticmethod
    def _need_reason(reason: str | None) -> None:
        if reason is None:
            raise UnprocessableError(
                copy.BUYING["reason_required"], details={"code": "reason_required"}
            )

    @staticmethod
    def _ensure_unsettled(bill: VendorBill) -> None:
        if bill.settled_amount > 0 or bill.status in {
            VendorBillStatus.PARTIALLY_PAID.value,
            VendorBillStatus.PAID.value,
        }:
            raise ConflictError(copy.BUYING["bill_settled"], details={"code": "bill_settled"})

    async def _require(self, vendor_bill_id: uuid.UUID, *, lock: bool = False) -> VendorBill:
        bill = await self._r.bills.get_one(vendor_bill_id, lock=lock)
        if bill is None:
            raise NotFoundError(
                copy.BUYING["bill_not_found"], context={"vendor_bill_id": str(vendor_bill_id)}
            )
        return bill

    @staticmethod
    def _issues(raw: builtins.list[dict[str, object]]) -> builtins.list[MatchIssueRead]:
        out: list[MatchIssueRead] = []
        for item in raw:
            code = str(item.get("code", ""))
            out.append(
                MatchIssueRead(
                    code=code,
                    label=copy.MATCH_ISSUE_LABELS.get(code, code),
                    severity=str(item.get("severity", "")),
                    detail={
                        str(k): str(v) for k, v in item.items() if k not in ("code", "severity")
                    },
                )
            )
        return out

    async def _reads(self, rows: builtins.list[VendorBill]) -> builtins.list[VendorBillRead]:
        names = await self._r.lookups.party_names([r.supplier_id for r in rows])
        pos = await self._r.lookups.purchase_order_refs(
            [r.purchase_order_id for r in rows if r.purchase_order_id is not None]
        )
        services = [r.id for r in rows if r.kind == VendorBillKind.SERVICE.value]
        allocated = await self._r.bill_allocations.totals(services)
        return [
            VendorBillRead(
                id=r.id,
                ref=r.ref,
                kind=VendorBillKind(r.kind),
                status=VendorBillStatus(r.status),
                status_label=copy.VENDOR_BILL_STATUS_LABELS[r.status],
                supplier_id=r.supplier_id,
                supplier_name=names.get(r.supplier_id),
                purchase_order_id=r.purchase_order_id,
                purchase_order_ref=pos.get(r.purchase_order_id) if r.purchase_order_id else None,
                supplier_bill_number=r.supplier_bill_number,
                bill_date=r.bill_date,
                due_date=r.due_date,
                currency=r.currency,
                minor_units=_digits(r.currency),
                match_type=MatchType(r.match_type),
                match_status=MatchStatus(r.match_status),
                match_status_label=copy.MATCH_STATUS_LABELS[r.match_status],
                issues=self._issues(r.match_issues),
                matched_at=r.matched_at,
                subtotal_amount=r.subtotal_amount,
                freight_amount=r.freight_amount,
                other_charges_amount=r.other_charges_amount,
                tax_amount=r.tax_amount,
                total_amount=r.total_amount,
                stated_total_amount=r.stated_total_amount,
                settled_amount=r.settled_amount,
                outstanding_amount=r.outstanding_amount,
                allocated_amount=allocated.get(r.id, Decimal(0)) if r.id in services else None,
                unallocated_amount=r.total_amount - allocated.get(r.id, Decimal(0))
                if r.id in services
                else None,
                status_reason=r.status_reason,
                approved_at=r.approved_at,
                approved_by=r.approved_by,
                approval_note=r.approval_note,
                notes=r.notes,
                version=r.version,
                archived_at=r.archived_at,
                created_at=r.created_at,
                updated_at=r.updated_at,
            )
            for r in rows
        ]

    async def _detail(self, bill: VendorBill) -> VendorBillDetail:
        [read] = await self._reads([bill])
        lines = await self._r.bill_lines.for_bill(bill.id)
        units = (
            {
                ln.id: ln.unit
                for ln in await self._r.lookups.purchase_order_lines(bill.purchase_order_id)
            }
            if bill.purchase_order_id is not None
            else {}
        )
        allocations = await self._allocation_reads(bill)
        return VendorBillDetail(
            **read.model_dump(),
            lines=[
                VendorBillLineRead(
                    id=ln.id,
                    line_no=ln.line_no,
                    purchase_order_line_id=ln.purchase_order_line_id,
                    product_id=ln.product_id,
                    cost_category=CostCategory(ln.cost_category) if ln.cost_category else None,
                    cost_category_label=copy.COST_CATEGORY_LABELS[ln.cost_category]
                    if ln.cost_category
                    else None,
                    description=ln.description,
                    quantity=ln.quantity,
                    unit=ln.unit,
                    unit_price=ln.unit_price,
                    line_amount=ln.line_amount,
                    po_unit=units.get(ln.purchase_order_line_id)
                    if ln.purchase_order_line_id
                    else None,
                    po_quantity=ln.po_quantity,
                    expected_amount=ln.expected_amount,
                    match_status=MatchStatus(ln.match_status),
                    match_status_label=copy.MATCH_STATUS_LABELS[ln.match_status],
                    issues=self._issues(ln.match_issues),
                    tax_amount=ln.tax_amount,
                    allocations=allocations.get(ln.id, []),
                )
                for ln in lines
            ],
        )

    async def _allocation_reads(
        self, bill: VendorBill
    ) -> dict[uuid.UUID, builtins.list[VendorBillAllocationRead]]:
        """A service bill's live allocations per line, with the shipment and order refs."""
        if bill.kind != VendorBillKind.SERVICE.value:
            return {}
        rows = await self._r.bill_allocations.live_for_bills([bill.id])
        shipments = await self._r.lookups.shipments(ids(a.shipment_id for a in rows))
        orders = await self._r.lookups.sales_orders(ids(a.sales_order_id for a in rows))
        out: dict[uuid.UUID, list[VendorBillAllocationRead]] = {}
        for a in rows:
            ship = shipments.get(a.shipment_id) if a.shipment_id else None
            order = orders.get(a.sales_order_id) if a.sales_order_id else None
            out.setdefault(a.vendor_bill_line_id, []).append(
                VendorBillAllocationRead(
                    id=a.id,
                    subject_type=BillAllocationSubject(a.subject_type),
                    shipment_id=a.shipment_id,
                    shipment_ref=ship.ref if ship else None,
                    sales_order_id=a.sales_order_id,
                    sales_order_ref=order.ref if order else None,
                    amount=a.amount,
                    note=a.note,
                    created_at=a.created_at,
                    created_by=a.created_by,
                )
            )
        return out

    # ------------------------------------------------------------ service bills (ADR 0370)

    async def _create_service(self, data: ServiceBillCreate) -> VendorBillDetail:
        currency = data.currency
        if not validate_currency(currency, tradable=True).ok:
            raise UnprocessableError(
                copy.BUYING_SERVICE["currency_invalid"], details={"code": "currency_invalid"}
            )
        supplier = await self._payee(data.supplier_id)
        key = bill_key(data.supplier_bill_number)
        await self._ensure_unique(supplier, key, exclude=None, number=data.supplier_bill_number)
        # Everything is checked before anything is written.
        priced = [service_line_amounts(n, ln, currency) for n, ln in enumerate(data.lines, 1)]
        taxes = [_exact(n, ln.tax_amount, currency) for n, ln in enumerate(data.lines, 1)]
        shares = [
            allocation_amounts(n, amount, ln.allocations, currency)
            for n, (ln, (_, _, _, amount)) in enumerate(zip(data.lines, priced, strict=True), 1)
        ]
        await self._check_subjects([a for ln in data.lines for a in ln.allocations])
        subtotal = sum((p[3] for p in priced), Decimal(0))
        tax = sum(taxes, Decimal(0))
        now = clock.now()
        bill = VendorBill(
            tenant_id=self._ctx.tenant_id,
            # The caller's entity, else the workspace default (no purchase order to follow).
            ref=await self._numbering.next("vendor_bill"),
            kind=VendorBillKind.SERVICE.value,
            status=VendorBillStatus.DRAFT.value,
            supplier_id=supplier,
            purchase_order_id=None,
            supplier_bill_number=data.supplier_bill_number,
            supplier_bill_key=key,
            bill_date=data.bill_date,
            due_date=data.due_date,
            currency=currency,
            match_type=MatchType.NONE.value,
            match_status=MatchStatus.NOT_APPLICABLE.value,
            match_issues=[],
            matched_at=now,
            subtotal_amount=subtotal,
            freight_amount=Decimal(0),
            other_charges_amount=Decimal(0),
            tax_amount=tax,
            total_amount=subtotal + tax,
            stated_total_amount=None,
            settled_amount=Decimal(0),
            outstanding_amount=subtotal + tax,
            notes=data.notes,
            created_by=self._ctx.actor_id,
            updated_by=self._ctx.actor_id,
        )
        bill = await self._r.bills.add(bill)
        lines = [
            VendorBillLine(
                tenant_id=self._ctx.tenant_id,
                vendor_bill_id=bill.id,
                line_no=n,
                purchase_order_line_id=None,
                product_id=None,
                cost_category=ln.cost_category.value,
                description=ln.description,
                quantity=quantity,
                unit=unit,
                unit_price=unit_price,
                line_amount=amount,
                tax_amount=line_tax,
                po_quantity=None,
                expected_amount=None,
                match_status=MatchStatus.NOT_APPLICABLE.value,
                match_issues=[],
            )
            for n, (ln, (quantity, unit, unit_price, amount), line_tax) in enumerate(
                zip(data.lines, priced, taxes, strict=True), 1
            )
        ]
        lines = await self._r.bill_lines.replace(bill.id, lines)
        await self._r.bill_allocations.add_all(
            [
                row
                for ln, line, amounts in zip(data.lines, lines, shares, strict=True)
                for row in self._allocation_rows(bill, line, ln.allocations, amounts)
            ]
        )
        allocated = sum((a for amounts in shares for a in amounts), Decimal(0))
        await self._log(
            action=AuditAction.CREATE,
            subject_type=VENDOR_BILL,
            subject_id=bill.id,
            summary=copy.BUYING_SERVICE["bill_created"].format(
                ref=bill.ref, number=bill.supplier_bill_number
            ),
            event="vendor_bill.created",
            # Events never carry amounts (the activity feed is workspace-wide, ADR 0025).
            payload={
                "ref": bill.ref,
                "kind": bill.kind,
                "purchase_order_id": None,
                "match_status": bill.match_status,
            },
            changes={
                "kind": {"from": None, "to": bill.kind},
                "total_amount": {"from": None, "to": format(bill.total_amount, "f")},
                "allocated_amount": {"from": None, "to": format(allocated, "f")},
            },
        )
        await self._r.bills.flush()
        await self._r.bills.refresh(bill)
        return await self._detail(bill)

    async def _update_service(
        self, vendor_bill_id: uuid.UUID, data: VendorBillUpdate, expected_version: int
    ) -> VendorBillDetail:
        """PATCH on a service bill changes its header only (ADR 0370)."""
        bill = await self._require(vendor_bill_id, lock=True)
        self._ensure_draft(bill)
        fields = data.model_fields_set
        if fields - SERVICE_HEADER_FIELDS:
            raise _service_fields(fields - SERVICE_HEADER_FIELDS)
        ensure_version(expected_version, bill.version)
        before = self._snapshot(bill)
        if "supplier_bill_number" in fields and data.supplier_bill_number is not None:
            key = bill_key(data.supplier_bill_number)
            await self._ensure_unique(
                bill.supplier_id, key, exclude=bill.id, number=data.supplier_bill_number
            )
            bill.supplier_bill_number = data.supplier_bill_number
            bill.supplier_bill_key = key
        if "bill_date" in fields and data.bill_date is not None:
            bill.bill_date = data.bill_date
        if "due_date" in fields:
            bill.due_date = data.due_date
        if bill.due_date is not None and bill.due_date < bill.bill_date:
            raise UnprocessableError(
                "The due date can't be before the bill date.", details={"code": "due_date"}
            )
        if "notes" in fields:
            bill.notes = data.notes
        self._touch(bill)
        await self._r.bills.flush()
        diff = changes_between(before, self._snapshot(bill))
        await self._log(
            action=AuditAction.UPDATE,
            subject_type=VENDOR_BILL,
            subject_id=bill.id,
            summary=copy.BUYING_SERVICE["bill_updated"].format(ref=bill.ref),
            event="vendor_bill.updated",
            payload={"ref": bill.ref, "fields": sorted(diff), "match_status": bill.match_status},
            changes=diff,
        )
        await self._r.bills.refresh(bill)
        return await self._detail(bill)

    async def put_allocations(
        self,
        vendor_bill_id: uuid.UUID,
        line_id: uuid.UUID,
        data: AllocationsPut,
        *,
        expected_version: int,
    ) -> VendorBillDetail:
        """Replace what a service-bill line charges to shipments and sales orders. The old
        allocations are archived; the bill's version moves on (ADR 0370)."""
        self._ensure_visible()
        bill = await self._require(vendor_bill_id, lock=True)
        if bill.archived_at is not None or bill.status == VendorBillStatus.CANCELLED.value:
            raise ConflictError(
                copy.BUYING_SERVICE["vendor_bill_locked"],
                details={"code": "vendor_bill_locked", "status": bill.status},
            )
        if bill.kind != VendorBillKind.SERVICE.value:
            raise UnprocessableError(
                copy.BUYING_SERVICE["service_bill_fields"].format(
                    kind=copy.VENDOR_BILL_KIND_LABELS[VendorBillKind.GOODS.value].lower(),
                    fields="allocations",
                ),
                details={
                    "code": "service_bill_fields",
                    "kind": VendorBillKind.GOODS.value,
                    "fields": ["allocations"],
                },
            )
        line = next(
            (ln for ln in await self._r.bill_lines.for_bill(bill.id) if ln.id == line_id), None
        )
        if line is None:
            raise NotFoundError(
                copy.BUYING_SERVICE["line_not_found"], context={"line_id": str(line_id)}
            )
        ensure_version(expected_version, bill.version)
        amounts = allocation_amounts(
            line.line_no, line.line_amount, data.allocations, bill.currency
        )
        await self._check_subjects(data.allocations)
        previous = [
            a
            for a in await self._r.bill_allocations.live_for_bills([bill.id])
            if a.vendor_bill_line_id == line.id
        ]
        await self._r.bill_allocations.archive_for_line(line.id, at=clock.now())
        await self._r.bill_allocations.add_all(
            self._allocation_rows(bill, line, data.allocations, amounts)
        )
        self._touch(bill)
        await self._log(
            action=AuditAction.UPDATE,
            subject_type=VENDOR_BILL,
            subject_id=bill.id,
            summary=copy.BUYING_SERVICE["allocations_changed"].format(ref=bill.ref, n=line.line_no),
            event="vendor_bill.allocations_changed",
            # No amounts in events (ADR 0122 §4 style).
            payload={
                "ref": bill.ref,
                "line_no": line.line_no,
                "allocations": len(amounts),
            },
            changes={
                "line_no": line.line_no,
                "allocations": {"from": len(previous), "to": len(amounts)},
                "allocated_amount": {
                    "from": format(
                        round_money(sum((a.amount for a in previous), Decimal(0)), bill.currency),
                        "f",
                    ),
                    "to": format(round_money(sum(amounts, Decimal(0)), bill.currency), "f"),
                },
            },
        )
        await self._r.bills.flush()
        await self._r.bills.refresh(bill)
        return await self._detail(bill)

    async def _payee(self, supplier_id: uuid.UUID) -> uuid.UUID:
        """A live party with a role we pay (ADR 0122 §3): never only buyer-side roles."""
        party = await self._r.lookups.live_party(supplier_id)
        if party is None:
            raise UnprocessableError(
                copy.BUYING["supplier_not_found"], details={"code": "supplier_not_found"}
            )
        if not {PartyRole(r) for r in party.roles} - BUYER_SIDE:
            raise UnprocessableError(
                copy.BUYING_SERVICE["payee_role"].format(
                    party=party.display_name or party.legal_name
                ),
                details={"code": "payee_role"},
            )
        return party.id

    async def _check_subjects(self, allocations: builtins.list[AllocationIn]) -> None:
        """Shipments and orders of this workspace (404 otherwise: RLS hides other workspaces'),
        and not archived (422 `shipment_archived` / `sales_order_archived`)."""
        shipments = await self._r.lookups.shipments(ids(a.shipment_id for a in allocations))
        orders = await self._r.lookups.sales_orders(ids(a.sales_order_id for a in allocations))
        for a in allocations:
            if a.shipment_id is not None:
                ship = shipments.get(a.shipment_id)
                if ship is None:
                    raise NotFoundError(
                        copy.BUYING_SERVICE["shipment_not_found"],
                        context={"shipment_id": str(a.shipment_id)},
                    )
                if not ship.live:
                    raise UnprocessableError(
                        copy.BUYING_SERVICE["shipment_archived"].format(ref=ship.ref),
                        details={"code": "shipment_archived", "shipment_id": str(ship.id)},
                    )
            if a.sales_order_id is not None:
                order = orders.get(a.sales_order_id)
                if order is None:
                    raise NotFoundError(
                        copy.BUYING_SERVICE["sales_order_not_found"],
                        context={"sales_order_id": str(a.sales_order_id)},
                    )
                if not order.live:
                    raise UnprocessableError(
                        copy.BUYING_SERVICE["sales_order_archived"].format(ref=order.ref),
                        details={"code": "sales_order_archived", "sales_order_id": str(order.id)},
                    )

    def _allocation_rows(
        self,
        bill: VendorBill,
        line: VendorBillLine,
        allocations: builtins.list[AllocationIn],
        amounts: builtins.list[Decimal],
    ) -> builtins.list[VendorBillAllocation]:
        return [
            VendorBillAllocation(
                tenant_id=self._ctx.tenant_id,
                vendor_bill_id=bill.id,
                vendor_bill_line_id=line.id,
                subject_type=a.subject_type.value,
                shipment_id=a.shipment_id,
                sales_order_id=a.sales_order_id,
                amount=amount,
                note=a.note,
                created_by=self._ctx.actor_id,
                updated_by=self._ctx.actor_id,
            )
            for a, amount in zip(allocations, amounts, strict=True)
        ]


def _po_line_id(line: VendorBillLine) -> uuid.UUID:
    assert line.purchase_order_line_id is not None  # goods lines only (CHECK line_kind)
    return line.purchase_order_line_id

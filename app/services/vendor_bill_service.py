"""Supplier bills matched to purchase orders and goods receipts (CST-01/02, PO-02; ADR 0141).

A bill is what we pay a supplier: roles that may not see costs get 403 `costs_hidden` on every
read (ADR 0025). Matching (`app/services/buying/matching.py`, pure) runs on every write, on
`/match`, and for draft bills whenever a receipt of their purchase order is posted or reversed.

Concurrency: every write takes the purchase order's row lock first, so two bills of one order are
never matched against each other's half-written quantities.
"""

from __future__ import annotations

import builtins
import re
import uuid
from datetime import date
from decimal import Decimal

from app.core import clock, copy
from app.core.buying_constants import (
    MatchStatus,
    MatchType,
    VendorBillStatus,
    VendorBillTransition,
)
from app.core.constants import AuditAction
from app.core.diff import changes_between
from app.core.exceptions import ConflictError, NotFoundError, UnprocessableError
from app.core.http import ensure_version, parse_if_match
from app.core.order_constants import PurchaseOrderStatus
from app.models.buying import VendorBill, VendorBillLine
from app.models.orders import PurchaseOrder, PurchaseOrderLine
from app.repositories.buying import BillFilters
from app.schemas.buying import (
    MatchIssueRead,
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
from app.services.pricing import round_money
from app.validators.iso import minor_units

# Bills are recorded against an issued purchase order that wasn't cancelled.
NOT_BILLABLE = frozenset({PurchaseOrderStatus.DRAFT.value, PurchaseOrderStatus.CANCELLED.value})
CHARGE_FIELDS = ("freight_amount", "other_charges_amount", "tax_amount", "stated_total_amount")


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
            ),
            cursor=cursor,
            limit=limit,
        )
        return Page(items=await self._reads(rows), next_cursor=next_cursor)

    async def get(self, vendor_bill_id: uuid.UUID) -> VendorBillDetail:
        self._ensure_visible()
        return await self._detail(await self._require(vendor_bill_id))

    # ------------------------------------------------------------ writes

    async def create(self, data: VendorBillCreate) -> VendorBillDetail:
        self._ensure_visible()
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
        po = await self._lock_po(found.purchase_order_id)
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
        po = await self._lock_po(found.purchase_order_id)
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
        po = await self._lock_po(found.purchase_order_id)
        bill = await self._require(vendor_bill_id, lock=True)
        self._ensure_live(bill)
        if expected_version is not None:
            ensure_version(expected_version, bill.version)
        current = VendorBillStatus(bill.status)
        target = data.to
        changes: dict[str, object] = {"status": {"from": current.value, "to": target.value}}
        if target is VendorBillTransition.APPROVED:
            self._expect(current, {VendorBillStatus.DRAFT}, target)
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
                    po_line_id=ln.purchase_order_line_id,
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

    async def _lock_po(self, purchase_order_id: uuid.UUID) -> PurchaseOrder:
        po = await self._r.lookups.purchase_order(purchase_order_id, lock=True)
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
        pos = await self._r.lookups.purchase_order_refs([r.purchase_order_id for r in rows])
        return [
            VendorBillRead(
                id=r.id,
                ref=r.ref,
                status=VendorBillStatus(r.status),
                status_label=copy.VENDOR_BILL_STATUS_LABELS[r.status],
                supplier_id=r.supplier_id,
                supplier_name=names.get(r.supplier_id),
                purchase_order_id=r.purchase_order_id,
                purchase_order_ref=pos.get(r.purchase_order_id),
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
        units = {
            ln.id: ln.unit
            for ln in await self._r.lookups.purchase_order_lines(bill.purchase_order_id)
        }
        return VendorBillDetail(
            **read.model_dump(),
            lines=[
                VendorBillLineRead(
                    id=ln.id,
                    line_no=ln.line_no,
                    purchase_order_line_id=ln.purchase_order_line_id,
                    product_id=ln.product_id,
                    description=ln.description,
                    quantity=ln.quantity,
                    unit=ln.unit,
                    unit_price=ln.unit_price,
                    line_amount=ln.line_amount,
                    po_unit=units.get(ln.purchase_order_line_id),
                    po_quantity=ln.po_quantity,
                    expected_amount=ln.expected_amount,
                    match_status=MatchStatus(ln.match_status),
                    match_status_label=copy.MATCH_STATUS_LABELS[ln.match_status],
                    issues=self._issues(ln.match_issues),
                )
                for ln in lines
            ],
        )

"""Goods receipts against purchase orders (GRN-01, ADR 0139): posted when recorded, reversed with a
reason. Each accepted line becomes a lot (ADR 0140); the PO lines keep what was received, accepted
and rejected in their own unit; draft supplier bills of the PO are matched again (ADR 0141).

Concurrency: the purchase order's row lock serialises every receipt and reversal of that PO, so
received quantities and the over-receipt check never race.
"""

from __future__ import annotations

import builtins
import uuid
from collections import defaultdict
from dataclasses import dataclass
from datetime import date
from decimal import ROUND_HALF_EVEN, Decimal

from app.core import clock, copy
from app.core.buying_constants import (
    GoodsReceiptStatus,
    LotSource,
    LotStatus,
    MovementKind,
    ReceiptDestination,
)
from app.core.constants import AuditAction
from app.core.exceptions import ConflictError, NotFoundError, UnprocessableError
from app.core.http import ensure_version
from app.core.order_constants import PurchaseOrderStatus
from app.core.shipment_constants import TERMINAL_STATUSES
from app.core.tenancy import TenantContext
from app.models.buying import GoodsReceipt, GoodsReceiptLine, Lot
from app.models.orders import PurchaseOrder, PurchaseOrderLine
from app.repositories.buying import BuyingRepositories, ContainerRef, ProductFacts, ReceiptFilters
from app.schemas.buying import (
    GoodsReceiptCreate,
    GoodsReceiptDetail,
    GoodsReceiptLineIn,
    GoodsReceiptLineRead,
    GoodsReceiptRead,
    GoodsReceiptReverse,
    GoodsReceiptUpdate,
)
from app.schemas.pagination import Page
from app.services.buying.quantities import QTY_PLACES, with_tolerance
from app.services.buying.support import (
    GOODS_RECEIPT,
    LOT,
    BuyingBase,
    fmt,
    ids,
    schedule_expiry,
    today,
)
from app.services.numbering_service import NumberingService
from app.services.product_units import UnitConverter
from app.services.vendor_bill_service import VendorBillService

PURCHASE_ORDER = "purchase_order"
# Goods arrive against an issued, open purchase order.
RECEIVABLE = frozenset(
    {
        PurchaseOrderStatus.ISSUED.value,
        PurchaseOrderStatus.ACKNOWLEDGED.value,
        PurchaseOrderStatus.IN_PRODUCTION.value,
        PurchaseOrderStatus.READY.value,
        PurchaseOrderStatus.DISPATCHED.value,
    }
)


@dataclass(frozen=True)
class _Planned:
    """One validated receipt line: quantities as counted, in the PO line's unit and in the
    product's unit (the lot's)."""

    n: int
    data: GoodsReceiptLineIn
    po_line: PurchaseOrderLine
    product: ProductFacts
    unit: str
    po_received: Decimal
    po_accepted: Decimal
    po_rejected: Decimal
    lot_qty: Decimal


def _net_price(line: PurchaseOrderLine) -> Decimal | None:
    if line.unit_price is None:
        return None
    return line.unit_price * (Decimal(100) - line.discount_pct) / Decimal(100)


class GoodsReceiptService(BuyingBase):
    def __init__(
        self,
        ctx: TenantContext,
        repos: BuyingRepositories,
        numbering: NumberingService,
        *,
        bills: VendorBillService,
        suppliers_visible: bool = True,
    ) -> None:
        # Receipts carry quantities, not prices; lot costs are not read here.
        super().__init__(
            ctx, repos, numbering, costs_visible=False, suppliers_visible=suppliers_visible
        )
        self._bills = bills

    # ------------------------------------------------------------ reads

    async def list(
        self,
        *,
        purchase_order_id: uuid.UUID | None = None,
        supplier_id: uuid.UUID | None = None,
        statuses: builtins.list[GoodsReceiptStatus] | None = None,
        q: str | None = None,
        cursor: str | None = None,
        limit: int | None = None,
    ) -> Page[GoodsReceiptRead]:
        rows, next_cursor = await self._r.receipts.search(
            ReceiptFilters(
                purchase_order_id=purchase_order_id,
                supplier_id=supplier_id,
                statuses=tuple(s.value for s in statuses) if statuses else None,
                q=q,
            ),
            cursor=cursor,
            limit=limit,
        )
        return Page(items=await self._reads(rows), next_cursor=next_cursor)

    async def get(self, goods_receipt_id: uuid.UUID) -> GoodsReceiptDetail:
        return await self._detail(await self._require(goods_receipt_id))

    # ------------------------------------------------------------ post

    async def create(self, data: GoodsReceiptCreate) -> GoodsReceiptDetail:
        po = await self._r.lookups.purchase_order(data.purchase_order_id, lock=True)
        if po is None or po.archived_at is not None:
            raise UnprocessableError(copy.BUYING["po_not_found"], details={"code": "po_not_found"})
        if po.status not in RECEIVABLE:
            raise ConflictError(
                copy.BUYING["po_not_receivable"],
                details={"code": "po_not_receivable", "status": po.status},
            )
        received_on = data.received_on or today()
        if received_on > today():
            raise UnprocessableError(copy.BUYING["future_date"], details={"code": "future_date"})
        if data.destination is ReceiptDestination.CONTAINER:
            assert data.container_id is not None
            await self._live_container(data.container_id)
        if data.location_id is not None:
            # The goods go to a live location of the purchase order's entity (ADR 0130).
            await self._live_location(data.location_id, entity_id=po.entity_id)

        po_lines = {ln.id: ln for ln in await self._r.lookups.purchase_order_lines(po.id)}
        products = await self._r.lookups.products(ids(ln.product_id for ln in po_lines.values()))
        converters = await self._converters(products)
        planned = [
            self._plan(n, ln, po_lines, products, converters, received_on)
            for n, ln in enumerate(data.lines, start=1)
        ]
        await self._check_over_receipt(planned)

        receipt = await self._r.receipts.add(
            GoodsReceipt(
                tenant_id=self._ctx.tenant_id,
                ref=await self._numbering.next("goods_receipt", entity_id=po.entity_id),
                status=GoodsReceiptStatus.POSTED.value,
                purchase_order_id=po.id,
                supplier_id=po.supplier_id,
                received_on=received_on,
                destination=data.destination.value,
                location_id=data.location_id,
                location_label=data.location_label,
                container_id=data.container_id,
                delivery_reference=data.delivery_reference,
                notes=data.notes,
                created_by=self._ctx.actor_id,
                updated_by=self._ctx.actor_id,
            )
        )
        lines = [
            GoodsReceiptLine(
                tenant_id=self._ctx.tenant_id,
                goods_receipt_id=receipt.id,
                line_no=p.n,
                purchase_order_line_id=p.po_line.id,
                product_id=p.po_line.product_id,
                unit=p.unit,
                received_qty=p.data.received_qty,
                accepted_qty=p.data.accepted_qty,
                rejected_qty=p.data.rejected_qty,
                po_unit=p.po_line.unit,
                po_received_qty=p.po_received,
                po_accepted_qty=p.po_accepted,
                po_rejected_qty=p.po_rejected,
                rejection_reason=p.data.rejection_reason,
            )
            for p in planned
        ]
        await self._r.receipt_lines.add_all(lines)
        for p in planned:
            p.po_line.received_qty += p.po_received
            p.po_line.accepted_qty += p.po_accepted
            p.po_line.rejected_qty += p.po_rejected
        self._touch(po)

        settings = await self._settings()
        lots: list[Lot] = []
        for p, line in zip(planned, lines, strict=True):
            if p.lot_qty <= 0:
                continue
            lot = await self._receive_lot(po, p, line, receipt)
            await schedule_expiry(
                self._r.timers, self._ctx, lot, alert_days=settings.expiry_alert_days
            )
            lots.append(lot)

        rejected = sum((p.po_rejected for p in planned), Decimal(0))
        summary = copy.BUYING["receipt_posted"].format(ref=receipt.ref, po=po.ref)
        await self._log(
            action=AuditAction.CREATE,
            subject_type=GOODS_RECEIPT,
            subject_id=receipt.id,
            summary=summary,
            event="goods_receipt.posted",
            payload={
                "ref": receipt.ref,
                "purchase_order_id": str(po.id),
                "lines": len(lines),
                "lots": [str(lot.id) for lot in lots],
            },
            changes={
                "lines": {
                    "from": None,
                    "to": [
                        {
                            "line_no": p.n,
                            "received": fmt(p.data.received_qty),
                            "accepted": fmt(p.data.accepted_qty),
                            "rejected": fmt(p.data.rejected_qty),
                            "unit": p.unit,
                        }
                        for p in planned
                    ],
                }
            },
        )
        await self._log(
            action=AuditAction.UPDATE,
            subject_type=PURCHASE_ORDER,
            subject_id=po.id,
            summary=summary,
            event="purchase_order.goods_received",
            payload={
                "ref": po.ref,
                "goods_receipt_id": str(receipt.id),
                "goods_receipt_ref": receipt.ref,
                "rejected": rejected > 0,
            },
            changes={"received": {"from": None, "to": receipt.ref}},
        )
        await self._bills.rematch_drafts(po)
        return await self._detail(receipt)

    def _plan(
        self,
        n: int,
        ln: GoodsReceiptLineIn,
        po_lines: dict[uuid.UUID, PurchaseOrderLine],
        products: dict[uuid.UUID, ProductFacts],
        converters: dict[uuid.UUID, UnitConverter],
        received_on: date,
    ) -> _Planned:
        po_line = po_lines.get(ln.purchase_order_line_id)
        if po_line is None:
            raise UnprocessableError(
                copy.BUYING["po_line_not_found"].format(n=n),
                details={"code": "po_line_not_found", "line": n},
            )
        if ln.received_qty != ln.accepted_qty + ln.rejected_qty:
            raise UnprocessableError(
                copy.BUYING["quantities_dont_add_up"].format(n=n),
                details={"code": "quantities_dont_add_up", "line": n},
            )
        if ln.rejected_qty > 0 and ln.rejection_reason is None:
            raise UnprocessableError(
                copy.BUYING["rejection_reason"].format(n=n),
                details={"code": "rejection_reason", "line": n},
            )
        if (
            ln.accepted_qty > 0
            and ln.lot is not None
            and ln.lot.expires_on is not None
            and ln.lot.expires_on < received_on
        ):
            raise UnprocessableError(
                copy.BUYING["expired_on_receipt"].format(
                    n=n, date=ln.lot.expires_on.strftime("%d %b %Y")
                ),
                details={"code": "expired_on_receipt", "line": n},
            )
        product = products[po_line.product_id]
        converter = converters[po_line.product_id]
        unit = ln.unit or po_line.unit
        po_received = self._convert(ln.received_qty, unit, po_line.unit, converter)
        po_accepted = self._convert(ln.accepted_qty, unit, po_line.unit, converter)
        po_rejected = self._convert(ln.rejected_qty, unit, po_line.unit, converter)
        lot_qty = (
            self._convert(ln.accepted_qty, unit, product.unit, converter)
            if ln.accepted_qty > 0
            else Decimal(0)
        )
        return _Planned(
            n=n,
            data=ln,
            po_line=po_line,
            product=product,
            unit=unit,
            po_received=po_received,
            po_accepted=po_accepted,
            po_rejected=po_rejected,
            lot_qty=lot_qty,
        )

    async def _check_over_receipt(self, planned: builtins.list[_Planned]) -> None:
        settings = await self._settings()
        incoming: dict[uuid.UUID, Decimal] = defaultdict(Decimal)
        first: dict[uuid.UUID, _Planned] = {}
        # Rejected goods go back and are replaced: only accepted goods count against the order.
        for p in planned:
            incoming[p.po_line.id] += p.po_accepted
            first.setdefault(p.po_line.id, p)
        for line_id, qty in incoming.items():
            p = first[line_id]
            total = p.po_line.accepted_qty + qty
            limit = with_tolerance(p.po_line.quantity, settings.over_receipt_pct)
            if total > limit:
                raise ConflictError(
                    copy.BUYING["over_receipt"].format(
                        n=p.n,
                        received=fmt(total),
                        unit=p.po_line.unit,
                        ordered=fmt(p.po_line.quantity),
                        pct=fmt(settings.over_receipt_pct),
                    ),
                    details={
                        "code": "over_receipt",
                        "line": p.n,
                        "received": fmt(total),
                        "ordered": fmt(p.po_line.quantity),
                        "unit": p.po_line.unit,
                    },
                )

    async def _receive_lot(
        self, po: PurchaseOrder, p: _Planned, line: GoodsReceiptLine, receipt: GoodsReceipt
    ) -> Lot:
        batch = p.data.lot
        net = _net_price(p.po_line)
        unit_cost = (
            (net * p.po_accepted / p.lot_qty).quantize(QTY_PLACES, rounding=ROUND_HALF_EVEN)
            if net is not None
            else None
        )
        lot = await self._r.lots.add(
            Lot(
                tenant_id=self._ctx.tenant_id,
                ref=await self._numbering.next("lot", entity_id=receipt.entity_id),
                product_id=p.po_line.product_id,
                unit=p.product.unit,
                status=LotStatus.AVAILABLE.value,
                source=LotSource.RECEIPT.value,
                batch_number=batch.batch_number if batch else None,
                manufactured_on=batch.manufactured_on if batch else None,
                expires_on=batch.expires_on if batch else None,
                origin_country=(batch.origin_country if batch else None) or po.origin_country,
                supplier_id=po.supplier_id,
                goods_receipt_id=receipt.id,
                goods_receipt_line_id=line.id,
                purchase_order_line_id=p.po_line.id,
                destination=receipt.destination,
                location_id=receipt.location_id,
                location_label=receipt.location_label,
                container_id=receipt.container_id,
                received_qty=p.lot_qty,
                on_hand_qty=p.lot_qty,
                allocated_qty=Decimal(0),
                unit_cost=unit_cost,
                cost_currency=po.currency if unit_cost is not None else None,
                created_by=self._ctx.actor_id,
                updated_by=self._ctx.actor_id,
            )
        )
        await self._movement(
            lot,
            kind=MovementKind.RECEIPT.value,
            quantity=p.lot_qty,
            occurred_on=receipt.received_on,
            reference=receipt.ref,
            goods_receipt_id=receipt.id,
        )
        await self._log(
            action=AuditAction.CREATE,
            subject_type=LOT,
            subject_id=lot.id,
            summary=copy.BUYING["lot_created"].format(
                ref=lot.ref, quantity=fmt(lot.received_qty), unit=lot.unit
            ),
            event="lot.received",
            payload={
                "ref": lot.ref,
                "product_id": str(lot.product_id),
                "goods_receipt_id": str(receipt.id),
                "quantity": fmt(lot.received_qty),
                "unit": lot.unit,
            },
            changes={"on_hand_qty": {"from": None, "to": fmt(lot.on_hand_qty)}},
        )
        return lot

    async def _live_container(self, container_id: uuid.UUID) -> ContainerRef:
        container = await self._r.lookups.container(container_id)
        if (
            container is None
            or not container.live
            or container.shipment_status in {s.value for s in TERMINAL_STATUSES}
        ):
            raise UnprocessableError(
                copy.BUYING["container_not_found"], details={"code": "container_not_found"}
            )
        return container

    # ------------------------------------------------------------ edit and reverse

    async def update(
        self, goods_receipt_id: uuid.UUID, data: GoodsReceiptUpdate, *, expected_version: int
    ) -> GoodsReceiptDetail:
        receipt = await self._require(goods_receipt_id, lock=True)
        if receipt.status == GoodsReceiptStatus.REVERSED.value:
            raise ConflictError(
                copy.BUYING["receipt_reversed"], details={"code": "receipt_reversed"}
            )
        ensure_version(expected_version, receipt.version)
        changes: dict[str, dict[str, object]] = {}
        for field, value in data.model_dump(exclude_unset=True).items():
            old = getattr(receipt, field)
            if old != value:
                changes[field] = {"from": old, "to": value}
                setattr(receipt, field, value)
        if changes:
            self._touch(receipt)
            await self._r.receipts.flush()
            await self._log(
                action=AuditAction.UPDATE,
                subject_type=GOODS_RECEIPT,
                subject_id=receipt.id,
                summary=copy.BUYING["receipt_updated"].format(ref=receipt.ref),
                event="goods_receipt.updated",
                payload={"ref": receipt.ref, "fields": sorted(changes)},
                changes=changes,
            )
            await self._r.receipts.refresh(receipt)
        return await self._detail(receipt)

    async def reverse(
        self,
        goods_receipt_id: uuid.UUID,
        data: GoodsReceiptReverse,
        *,
        expected_version: int | None,
    ) -> GoodsReceiptDetail:
        found = await self._require(goods_receipt_id)
        # Lock order: the purchase order, then the receipt, then its lots (as `create`).
        po = await self._r.lookups.purchase_order(found.purchase_order_id, lock=True)
        assert po is not None
        receipt = await self._require(goods_receipt_id, lock=True)
        if expected_version is not None:
            ensure_version(expected_version, receipt.version)
        if receipt.status == GoodsReceiptStatus.REVERSED.value:
            raise ConflictError(
                copy.BUYING["already_reversed"], details={"code": "already_reversed"}
            )
        lines = (await self._r.receipt_lines.for_receipts([receipt.id]))[receipt.id]
        lots = await self._r.lots.lock_many(
            [lot.id for lot in await self._r.lots.for_receipt(receipt.id)]
        )
        moved = await self._r.movements.lots_moved_since_receipt([lot.id for lot in lots])
        in_use = [
            lot
            for lot in lots
            if lot.allocated_qty > 0 or lot.on_hand_qty != lot.received_qty or lot.id in moved
        ]
        if in_use:
            refs = [lot.ref for lot in in_use]
            raise ConflictError(
                copy.BUYING["lots_in_use"].format(refs=", ".join(refs[:5])),
                details={"code": "lots_in_use", "refs": refs[:5]},
            )

        po_lines = {ln.id: ln for ln in await self._r.lookups.purchase_order_lines(po.id)}
        back: dict[uuid.UUID, tuple[Decimal, Decimal, Decimal]] = defaultdict(
            lambda: (Decimal(0), Decimal(0), Decimal(0))
        )
        for ln in lines:
            r, a, j = back[ln.purchase_order_line_id]
            back[ln.purchase_order_line_id] = (
                r + ln.po_received_qty,
                a + ln.po_accepted_qty,
                j + ln.po_rejected_qty,
            )
        await self._ensure_not_billed(po_lines, back)

        for line_id, (r, a, j) in back.items():
            pol = po_lines[line_id]
            pol.received_qty -= r
            pol.accepted_qty -= a
            pol.rejected_qty -= j
        self._touch(po)

        now = clock.now()
        for lot in lots:
            qty, was = lot.on_hand_qty, lot.status
            lot.status = LotStatus.REVERSED.value
            lot.on_hand_qty = Decimal(0)
            self._touch(lot)
            await self._movement(
                lot,
                kind=MovementKind.RECEIPT_REVERSAL.value,
                quantity=-qty,
                occurred_on=now.date(),
                reason=data.reason,
                reference=receipt.ref,
                goods_receipt_id=receipt.id,
            )
            await self._r.timers.cancel_for_subject(LOT, lot.id)
            await self._log(
                action=AuditAction.UPDATE,
                subject_type=LOT,
                subject_id=lot.id,
                summary=copy.BUYING["receipt_reversed_summary"].format(
                    ref=receipt.ref, reason=data.reason
                ),
                event="lot.reversed",
                payload={"ref": lot.ref, "goods_receipt_id": str(receipt.id)},
                changes={
                    "status": {"from": was, "to": LotStatus.REVERSED.value},
                    "on_hand_qty": {"from": fmt(qty), "to": "0"},
                },
            )

        receipt.status = GoodsReceiptStatus.REVERSED.value
        receipt.reversed_at = now
        receipt.reversed_by = self._ctx.actor_id
        receipt.reversal_reason = data.reason
        self._touch(receipt)
        summary = copy.BUYING["receipt_reversed_summary"].format(
            ref=receipt.ref, reason=data.reason
        )
        await self._log(
            action=AuditAction.UPDATE,
            subject_type=GOODS_RECEIPT,
            subject_id=receipt.id,
            summary=summary,
            event="goods_receipt.reversed",
            payload={"ref": receipt.ref, "reason": data.reason},
            changes={
                "status": {
                    "from": GoodsReceiptStatus.POSTED.value,
                    "to": GoodsReceiptStatus.REVERSED.value,
                }
            },
        )
        await self._log(
            action=AuditAction.UPDATE,
            subject_type=PURCHASE_ORDER,
            subject_id=po.id,
            summary=summary,
            event="purchase_order.receipt_reversed",
            payload={"ref": po.ref, "goods_receipt_id": str(receipt.id)},
            changes={"received": {"from": receipt.ref, "to": None}},
        )
        await self._r.receipts.flush()
        await self._bills.rematch_drafts(po)
        await self._r.receipts.refresh(receipt)
        return await self._detail(receipt)

    async def _ensure_not_billed(
        self,
        po_lines: dict[uuid.UUID, PurchaseOrderLine],
        back: dict[uuid.UUID, tuple[Decimal, Decimal, Decimal]],
    ) -> None:
        """An approved three-way bill must stay covered by what was accepted (ADR 0139 §3)."""
        billed: dict[uuid.UUID, Decimal] = defaultdict(Decimal)
        refs: dict[uuid.UUID, set[str]] = defaultdict(set)
        for line_id, qty, ref in await self._r.bill_lines.approved_three_way(list(back)):
            billed[line_id] += qty
            refs[line_id].add(ref)
        settings = await self._settings()
        for line_id, (_, accepted, _) in back.items():
            remaining = po_lines[line_id].accepted_qty - accepted
            if billed[line_id] > with_tolerance(remaining, settings.quantity_tolerance_pct):
                names = sorted(refs[line_id])
                raise ConflictError(
                    copy.BUYING["receipt_billed"].format(refs=", ".join(names)),
                    details={"code": "receipt_billed", "refs": names},
                )

    # ------------------------------------------------------------ helpers

    async def _require(self, goods_receipt_id: uuid.UUID, *, lock: bool = False) -> GoodsReceipt:
        receipt = await self._r.receipts.get_one(goods_receipt_id, lock=lock)
        if receipt is None:
            raise NotFoundError(
                copy.BUYING["receipt_not_found"],
                context={"goods_receipt_id": str(goods_receipt_id)},
            )
        return receipt

    async def _reads(self, rows: builtins.list[GoodsReceipt]) -> builtins.list[GoodsReceiptRead]:
        pos = await self._r.lookups.purchase_order_refs([r.purchase_order_id for r in rows])
        names = await self._r.lookups.party_names([r.supplier_id for r in rows])
        containers = await self._r.lookups.containers(
            [r.container_id for r in rows if r.container_id is not None]
        )
        out: list[GoodsReceiptRead] = []
        for r in rows:
            container = containers.get(r.container_id) if r.container_id else None
            out.append(
                GoodsReceiptRead.model_validate(r).model_copy(
                    update={
                        "purchase_order_ref": pos.get(r.purchase_order_id),
                        "supplier_name": names.get(r.supplier_id),
                        "container_number": container.number if container else None,
                    }
                    | (
                        {}
                        if self._suppliers_visible
                        else {"supplier_id": None, "supplier_name": None}
                    )
                )
            )
        return out

    async def _detail(self, receipt: GoodsReceipt) -> GoodsReceiptDetail:
        [read] = await self._reads([receipt])
        lines = (await self._r.receipt_lines.for_receipts([receipt.id]))[receipt.id]
        products = await self._r.lookups.products(ids(ln.product_id for ln in lines))
        lots = {
            lot.goods_receipt_line_id: lot for lot in await self._r.lots.for_receipt(receipt.id)
        }
        return GoodsReceiptDetail(
            **read.model_dump(),
            lines=[
                GoodsReceiptLineRead.model_validate(ln).model_copy(
                    update={
                        "product_sku": products[ln.product_id].sku
                        if ln.product_id in products
                        else None,
                        "product_name": products[ln.product_id].name
                        if ln.product_id in products
                        else None,
                        "lot_id": lots[ln.id].id if ln.id in lots else None,
                        "lot_ref": lots[ln.id].ref if ln.id in lots else None,
                    }
                )
                for ln in lines
            ],
        )

"""Sales orders and proforma invoices: create, edit, issue the PI number, move through the pipeline,
and raise purchase orders to suppliers (one per supplier) from the order's lines."""

from __future__ import annotations

import builtins
import uuid

from app.core import clock, copy
from app.core.constants import AuditAction, PartyRole
from app.core.diff import changes_between
from app.core.exceptions import ConflictError, NotFoundError
from app.core.http import ensure_version
from app.core.order_constants import (
    CostSource,
    OrderGroupBy,
    PricingStatus,
    PurchaseOrderStatus,
    SalesOrderStatus,
)
from app.models.orders import PurchaseOrder, PurchaseOrderLine, SalesOrder, SalesOrderLine
from app.repositories.orders import ListFilters
from app.schemas.orders import (
    Board,
    ProformaIssue,
    PurchaseOrderSplit,
    PurchaseOrderSplitRequest,
    SalesOrderCreate,
    SalesOrderDetail,
    SalesOrderLineIn,
    SalesOrderRead,
    SalesOrderTransition,
    SalesOrderUpdate,
    SkippedLine,
)
from app.schemas.pagination import Page
from app.services.order_states import (
    SALES_ORDER_OPEN,
    SALES_ORDER_PRICES_EDITABLE,
    SALES_ORDER_TRANSITIONS,
    ensure_transition,
)
from app.services.order_support import BOARD_PER_GROUP, OrderBase, missing_text, today

SUBJECT = "sales_order"

# Fields that change what the buyer pays: only while the order is a draft (before its PI).
PRICE_FIELDS = frozenset(
    {
        "currency",
        "incoterm",
        "incoterm_place",
        "insurance_cover_pct",
        "freight_amount",
        "insurance_amount",
        "insurance_rate_pct",
        "discount_pct",
        "discount_amount",
        "payment_terms",
        "advance_pct",
        "advance_amount",
        "lines",
    }
)
# Sales order statuses from which suppliers may be ordered: the buyer has committed.
PURCHASABLE = frozenset({SalesOrderStatus.CONFIRMED, SalesOrderStatus.PARTIALLY_SHIPPED})


def build_lines(
    data: builtins.list[SalesOrderLineIn], tenant_id: uuid.UUID, sales_order_id: uuid.UUID
) -> builtins.list[SalesOrderLine]:
    return [
        SalesOrderLine(
            tenant_id=tenant_id,
            sales_order_id=sales_order_id,
            line_no=no,
            product_id=ln.product_id,
            description=ln.description,
            quantity=ln.quantity,
            unit=ln.unit,
            packing=ln.packing,
            unit_price=ln.unit_price,
            discount_pct=ln.discount_pct,
            unit_cost=ln.unit_cost,
            cost_source=CostSource.MANUAL.value if ln.unit_cost is not None else None,
            supplier_id=ln.supplier_id,
        )
        for no, ln in enumerate(data, start=1)
    ]


class SalesOrderService(OrderBase):
    # ------------------------------------------------------------ reads

    async def list(
        self,
        *,
        statuses: builtins.list[SalesOrderStatus] | None = None,
        customer_id: uuid.UUID | None = None,
        q: str | None = None,
        cursor: str | None = None,
        limit: int | None = None,
    ) -> Page[SalesOrderRead]:
        filters = ListFilters(
            statuses=tuple(s.value for s in statuses) if statuses else None,
            party_id=customer_id,
            q=q,
        )
        rows, next_cursor = await self._r.sales_orders.search(filters, cursor=cursor, limit=limit)
        return Page(items=await self._reads(rows), next_cursor=next_cursor)

    async def board(
        self,
        *,
        group_by: OrderGroupBy,
        statuses: builtins.list[SalesOrderStatus] | None = None,
        customer_id: uuid.UUID | None = None,
        q: str | None = None,
        show_empty: bool = False,
        per_group: int = BOARD_PER_GROUP,
    ) -> Board[SalesOrderRead]:
        filters = ListFilters(
            statuses=tuple(s.value for s in statuses) if statuses else None,
            party_id=customer_id,
            q=q,
        )
        return await self._board(
            stats=await self._r.sales_orders.group_stats(filters, group_by.value),
            heads=await self._r.sales_orders.group_heads(filters, group_by.value, per_group),
            group_by=group_by.value,
            statuses=statuses or list(SalesOrderStatus),
            show_empty=show_empty,
            per_group=per_group,
            empty_label=copy.ORDERS["no_customer"],
            totals_visible=True,
            to_reads=self._reads,
        )

    async def get(self, sales_order_id: uuid.UUID) -> SalesOrderDetail:
        return await self.sales_order_detail(await self._require(sales_order_id))

    # ------------------------------------------------------------ writes

    async def create(self, data: SalesOrderCreate) -> SalesOrderDetail:
        await self._party(data.customer_id, PartyRole.CUSTOMER)
        await self._products(ln.product_id for ln in data.lines)
        await self._suppliers(ln.supplier_id for ln in data.lines)
        self._check_line_currency(data.currency, data.lines)
        header = data.model_dump(exclude={"lines", "advance_pct", "advance_amount"})
        so = await self._r.sales_orders.add(
            SalesOrder(
                tenant_id=self._ctx.tenant_id,
                created_by=self._ctx.actor_id,
                updated_by=self._ctx.actor_id,
                ref=await self._numbering.next("sales_order"),
                status=SalesOrderStatus.DRAFT.value,
                pricing_missing=[],
                **header,
            )
        )
        lines = await self._r.sales_order_lines.replace(
            so.id, build_lines(data.lines, self._ctx.tenant_id, so.id)
        )
        self._reprice(so, lines)
        self._apply_advance(so, pct=data.advance_pct, amount=data.advance_amount)
        await self._r.sales_orders.flush()
        await self._r.sales_orders.refresh(so)
        await self._log(
            action=AuditAction.CREATE,
            subject_type=SUBJECT,
            subject_id=so.id,
            summary=f"Created sales order {so.ref}",
            event="sales_order.created",
            payload={"ref": so.ref},
        )
        return await self.sales_order_detail(so)

    async def update(
        self, sales_order_id: uuid.UUID, data: SalesOrderUpdate, *, expected_version: int
    ) -> SalesOrderDetail:
        so = await self._require(sales_order_id, lock=True)
        ensure_version(expected_version, so.version)
        touched = set(data.model_fields_set)
        if touched & PRICE_FIELDS:
            self._ensure_not_terminal("sales order", so.status, SALES_ORDER_PRICES_EDITABLE)
        else:
            self._ensure_not_terminal("sales order", so.status, SALES_ORDER_OPEN)
        before = SalesOrderRead.model_validate(so).model_dump(mode="json")
        changes = data.model_dump(
            exclude_unset=True, exclude={"lines", "advance_pct", "advance_amount"}
        )
        for field, value in changes.items():
            setattr(so, field, value)
        lines = await self._r.sales_order_lines.for_parent(so.id)
        if data.lines is not None:
            await self._products(ln.product_id for ln in data.lines)
            await self._suppliers(ln.supplier_id for ln in data.lines)
            lines = await self._r.sales_order_lines.replace(
                so.id, build_lines(data.lines, self._ctx.tenant_id, so.id)
            )
        if data.lines is not None or "currency" in changes:
            self._check_line_currency(so.currency, data.lines or [])
        self._reprice(so, lines)
        if {"advance_pct", "advance_amount"} & touched:
            self._apply_advance(so, pct=data.advance_pct, amount=data.advance_amount)
        else:
            self._apply_advance(so, pct=so.advance_pct, amount=so.advance_amount)
        self._touch(so)
        await self._r.sales_orders.flush()
        await self._r.sales_orders.refresh(so)
        after = SalesOrderRead.model_validate(so).model_dump(mode="json")
        diff = changes_between(before, after)
        if data.lines is not None:
            diff["lines"] = {"changed": True}
        await self._log(
            action=AuditAction.UPDATE,
            subject_type=SUBJECT,
            subject_id=so.id,
            summary=f"Updated sales order {so.ref}",
            event="sales_order.updated",
            payload={"fields": sorted(diff)},
            changes=diff,
        )
        return await self.sales_order_detail(so)

    async def transition(
        self,
        sales_order_id: uuid.UUID,
        data: SalesOrderTransition,
        *,
        expected_version: int | None,
    ) -> SalesOrderDetail:
        if data.to is SalesOrderStatus.PI_ISSUED:
            return await self.issue_pi(
                sales_order_id, ProformaIssue(), expected_version=expected_version
            )
        so = await self._require(sales_order_id, lock=True)
        if expected_version is not None:
            ensure_version(expected_version, so.version)
        current = SalesOrderStatus(so.status)
        ensure_transition(
            "sales order", SALES_ORDER_TRANSITIONS, current, data.to, reason=data.reason
        )
        so.status = data.to.value
        if data.to is SalesOrderStatus.CONFIRMED:
            so.confirmed_at = clock.now()
        if data.reason:
            so.status_reason = data.reason
        self._touch(so)
        await self._log(
            action=AuditAction.UPDATE,
            subject_type=SUBJECT,
            subject_id=so.id,
            summary=f"Sales order {so.ref}: {current.value} → {data.to.value}",
            event=f"sales_order.{data.to.value}",
            payload={
                "ref": so.ref,
                "from": current.value,
                "to": data.to.value,
                "reason": data.reason,
            },
            changes={"status": {"from": current.value, "to": data.to.value}},
        )
        await self._r.sales_orders.flush()
        await self._r.sales_orders.refresh(so)
        return await self.sales_order_detail(so)

    async def issue_pi(
        self, sales_order_id: uuid.UUID, data: ProformaIssue, *, expected_version: int | None
    ) -> SalesOrderDetail:
        so = await self._require(sales_order_id, lock=True)
        if expected_version is not None:
            ensure_version(expected_version, so.version)
        if so.pi_number is not None:
            raise ConflictError(copy.ORDERS["pi_already_issued"].format(number=so.pi_number))
        current = SalesOrderStatus(so.status)
        ensure_transition(
            "sales order", SALES_ORDER_TRANSITIONS, current, SalesOrderStatus.PI_ISSUED
        )
        if so.pricing_status != PricingStatus.COMPLETE.value:
            raise ConflictError(
                copy.ORDERS["pi_needs_lines"],
                details={"missing": so.pricing_missing, "text": missing_text(so.pricing_missing)},
            )
        self._ensure_named_place(so.incoterm, so.incoterm_place)
        so.pi_number = await self._numbering.next("proforma")
        so.pi_date = data.pi_date or today()
        so.status = SalesOrderStatus.PI_ISSUED.value
        self._touch(so)
        await self._log(
            action=AuditAction.UPDATE,
            subject_type=SUBJECT,
            subject_id=so.id,
            summary=f"Issued proforma invoice {so.pi_number}",
            event="sales_order.pi_issued",
            payload={"ref": so.ref, "pi_number": so.pi_number},
            changes={
                "status": {"from": current.value, "to": so.status},
                "pi_number": {"from": None, "to": so.pi_number},
            },
        )
        await self._r.sales_orders.flush()
        await self._r.sales_orders.refresh(so)
        return await self.sales_order_detail(so)

    async def create_purchase_orders(
        self, sales_order_id: uuid.UUID, data: PurchaseOrderSplitRequest
    ) -> PurchaseOrderSplit:
        so = await self._require(sales_order_id, lock=True)
        if SalesOrderStatus(so.status) not in PURCHASABLE:
            raise ConflictError(
                copy.ORDERS["purchase_needs_confirmed"], details={"status": so.status}
            )
        lines = await self._r.sales_order_lines.for_parent(so.id)
        ordered = await self._r.purchase_order_lines.ordered_sales_lines([ln.id for ln in lines])
        wanted = set(data.supplier_ids) if data.supplier_ids else None
        by_supplier: dict[uuid.UUID, list[SalesOrderLine]] = {}
        skipped: list[SkippedLine] = []
        for ln in lines:
            reason = None
            if ln.id in ordered:
                reason = "already_ordered"
            elif ln.supplier_id is None:
                reason = "no_supplier"
            elif wanted is not None and ln.supplier_id not in wanted:
                reason = "not_selected"
            if reason:
                skipped.append(SkippedLine(line_id=ln.id, line_no=ln.line_no, reason=reason))
                continue
            assert ln.supplier_id is not None
            by_supplier.setdefault(ln.supplier_id, []).append(ln)
        if not by_supplier:
            raise ConflictError(copy.ORDERS["no_lines_for_purchase"])
        no_cost = [
            ln.line_no for group in by_supplier.values() for ln in group if ln.unit_cost is None
        ]
        if no_cost:
            raise ConflictError(copy.ORDERS["lines_need_costs"], details={"lines": no_cost})
        names = {}
        for supplier_id in by_supplier:
            names[supplier_id] = (await self._party(supplier_id, PartyRole.SUPPLIER)).name

        created = []
        for supplier_id in sorted(by_supplier, key=lambda s: names[s].casefold()):
            group = by_supplier[supplier_id]
            po, _ = await self._insert_purchase_order(
                PurchaseOrder(
                    ref=await self._numbering.next("purchase_order"),
                    status=PurchaseOrderStatus.DRAFT.value,
                    supplier_id=supplier_id,
                    sales_order_id=so.id,
                    trade_direction=so.trade_direction,
                    # Supplier costs are kept in the order currency (ADR 0023).
                    currency=so.currency,
                    incoterm=data.incoterm.value if data.incoterm else None,
                    incoterm_place=data.incoterm_place,
                    payment_terms=data.payment_terms,
                    order_date=today(),
                    cargo_ready_date=data.cargo_ready_date,
                ),
                [
                    PurchaseOrderLine(
                        line_no=no,
                        sales_order_line_id=ln.id,
                        product_id=ln.product_id,
                        description=ln.description,
                        quantity=ln.quantity,
                        unit=ln.unit,
                        packing=ln.packing,
                        unit_price=ln.unit_cost,
                    )
                    for no, ln in enumerate(group, start=1)
                ],
            )
            await self._log(
                action=AuditAction.CREATE,
                subject_type="purchase_order",
                subject_id=po.id,
                summary=f"Created purchase order {po.ref} for {names[supplier_id]} "
                f"from sales order {so.ref}",
                event="purchase_order.created",
                payload={"ref": po.ref, "sales_order_id": str(so.id), "lines": len(group)},
            )
            created.append(po)
        return PurchaseOrderSplit(
            purchase_orders=[await self.purchase_order_detail(po) for po in created],
            skipped=skipped,
        )

    # ------------------------------------------------------------ helpers

    async def _require(self, sales_order_id: uuid.UUID, *, lock: bool = False) -> SalesOrder:
        so = await self._r.sales_orders.get_one(sales_order_id, lock=lock)
        if so is None:
            raise NotFoundError(
                copy.ORDERS["sales_order_not_found"],
                context={"sales_order_id": str(sales_order_id)},
            )
        return so

    async def _reads(self, rows: builtins.list[SalesOrder]) -> builtins.list[SalesOrderRead]:
        names = await self._names(r.customer_id for r in rows)
        return [self.sales_order_read(r, names) for r in rows]

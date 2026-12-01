"""Purchase orders to suppliers: create (directly, or from a sales order via SalesOrderService),
edit drafts, move through the supplier pipeline. Amounts are costs: hidden from roles that may not
see them (ADR 0025)."""

from __future__ import annotations

import builtins
import uuid

from app.core import copy
from app.core.access_policy import FieldClass, SensitiveResource
from app.core.constants import AuditAction, PartyRole
from app.core.diff import changes_between
from app.core.exceptions import ConflictError, NotFoundError
from app.core.http import ensure_version
from app.core.order_constants import PurchaseOrderGroupBy, PurchaseOrderStatus
from app.models.orders import PurchaseOrder, PurchaseOrderLine
from app.repositories.orders import ListFilters
from app.schemas.orders import (
    Board,
    PurchaseOrderCreate,
    PurchaseOrderDetail,
    PurchaseOrderLineIn,
    PurchaseOrderRead,
    PurchaseOrderTransition,
    PurchaseOrderUpdate,
)
from app.schemas.pagination import Page
from app.services.order_states import (
    PURCHASE_ORDER_OPEN,
    PURCHASE_ORDER_PRICES_EDITABLE,
    PURCHASE_ORDER_TRANSITIONS,
    ensure_transition,
)
from app.services.order_support import BOARD_PER_GROUP, OrderBase, costs_hidden_error, today

SUBJECT = "purchase_order"
# Header fields that stay editable after the order is issued (PO-04).
OPERATIONAL_FIELDS = frozenset({"cargo_ready_date", "notes", "acknowledged_on"})
# Statuses in which the supplier's confirmation can be recorded.
ACKNOWLEDGEABLE = frozenset(
    {
        PurchaseOrderStatus.ISSUED.value,
        PurchaseOrderStatus.ACKNOWLEDGED.value,
        PurchaseOrderStatus.IN_PRODUCTION.value,
        PurchaseOrderStatus.READY.value,
    }
)


def build_lines(data: builtins.list[PurchaseOrderLineIn]) -> builtins.list[PurchaseOrderLine]:
    return [
        PurchaseOrderLine(
            line_no=no,
            product_id=ln.product_id,
            description=ln.description,
            quantity=ln.quantity,
            unit=ln.unit,
            packing=ln.packing,
            unit_price=ln.unit_price,
            discount_pct=ln.discount_pct,
        )
        for no, ln in enumerate(data, start=1)
    ]


class PurchaseOrderService(OrderBase):
    RESOURCE = SensitiveResource.PURCHASE_ORDER

    async def list(
        self,
        *,
        statuses: builtins.list[PurchaseOrderStatus] | None = None,
        supplier_id: uuid.UUID | None = None,
        sales_order_id: uuid.UUID | None = None,
        q: str | None = None,
        cursor: str | None = None,
        limit: int | None = None,
    ) -> Page[PurchaseOrderRead]:
        filters = ListFilters(
            statuses=tuple(s.value for s in statuses) if statuses else None,
            party_id=supplier_id,
            sales_order_id=sales_order_id,
            q=q,
        )
        rows, next_cursor = await self._r.purchase_orders.search(
            filters, cursor=cursor, limit=limit
        )
        return Page(items=await self._reads(rows), next_cursor=next_cursor)

    async def board(
        self,
        *,
        group_by: PurchaseOrderGroupBy,
        statuses: builtins.list[PurchaseOrderStatus] | None = None,
        supplier_id: uuid.UUID | None = None,
        sales_order_id: uuid.UUID | None = None,
        q: str | None = None,
        show_empty: bool = False,
        per_group: int = BOARD_PER_GROUP,
    ) -> Board[PurchaseOrderRead]:
        if group_by is PurchaseOrderGroupBy.SUPPLIER and not self._sees(FieldClass.SUPPLIER):
            # Grouping by supplier would show who they are (ADR 0145).
            raise costs_hidden_error()
        filters = ListFilters(
            statuses=tuple(s.value for s in statuses) if statuses else None,
            party_id=supplier_id,
            sales_order_id=sales_order_id,
            q=q,
        )
        return await self._board(
            stats=await self._r.purchase_orders.group_stats(filters, group_by.value),
            heads=await self._r.purchase_orders.group_heads(filters, group_by.value, per_group),
            group_by=group_by.value,
            statuses=statuses or list(PurchaseOrderStatus),
            show_empty=show_empty,
            per_group=per_group,
            empty_label=copy.ORDERS["no_supplier"],
            totals_visible=self._sees(FieldClass.COST),
            to_reads=self._reads,
        )

    async def get(self, purchase_order_id: uuid.UUID) -> PurchaseOrderDetail:
        return await self.purchase_order_detail(await self._require(purchase_order_id))

    async def create(self, data: PurchaseOrderCreate) -> PurchaseOrderDetail:
        self._ensure_purchase_orders_writable()
        await self._party(data.supplier_id, PartyRole.SUPPLIER)
        if data.sales_order_id is not None:
            so = await self._r.sales_orders.get_one(data.sales_order_id)
            if so is None:
                raise NotFoundError(copy.ORDERS["sales_order_not_found"])
            self._ensure_live(so)
        await self._products(ln.product_id for ln in data.lines)
        self._check_line_currency(data.currency, data.lines)
        header = data.model_dump(exclude={"lines"})
        header["order_date"] = header["order_date"] or today()
        po, _ = await self._insert_purchase_order(
            PurchaseOrder(
                ref=await self._numbering.next("purchase_order"),
                status=PurchaseOrderStatus.DRAFT.value,
                **header,
            ),
            build_lines(data.lines),
        )
        await self._log(
            action=AuditAction.CREATE,
            subject_type=SUBJECT,
            subject_id=po.id,
            summary=f"Created purchase order {po.ref}",
            event="purchase_order.created",
            payload={"ref": po.ref},
        )
        return await self.purchase_order_detail(po)

    async def update(
        self, purchase_order_id: uuid.UUID, data: PurchaseOrderUpdate, *, expected_version: int
    ) -> PurchaseOrderDetail:
        po = await self._require(purchase_order_id, lock=True)
        self._ensure_live(po)
        ensure_version(expected_version, po.version)
        if set(data.model_fields_set) - OPERATIONAL_FIELDS:
            # Prices and the supplier are what a hidden-cost caller can't see: not theirs to set.
            self._ensure_purchase_orders_writable()
            self._ensure_not_terminal("purchase order", po.status, PURCHASE_ORDER_PRICES_EDITABLE)
        else:
            self._ensure_not_terminal("purchase order", po.status, PURCHASE_ORDER_OPEN)
        if data.acknowledged_on is not None and po.status not in ACKNOWLEDGEABLE:
            raise ConflictError(
                copy.SALES["ack_status"], details={"code": "ack_status", "status": po.status}
            )
        before = PurchaseOrderRead.model_validate(po).model_dump(mode="json")
        changes = data.model_dump(exclude_unset=True, exclude={"lines"})
        for field, value in changes.items():
            setattr(po, field, value)
        acknowledged = (
            data.acknowledged_on is not None and po.status == PurchaseOrderStatus.ISSUED.value
        )
        if acknowledged:
            # Recording the supplier's confirmation moves an issued order on (PO-04).
            ensure_transition(
                "purchase order",
                PURCHASE_ORDER_TRANSITIONS,
                PurchaseOrderStatus.ISSUED,
                PurchaseOrderStatus.ACKNOWLEDGED,
            )
            po.status = PurchaseOrderStatus.ACKNOWLEDGED.value
        lines = await self._r.purchase_order_lines.for_parent(po.id)
        if data.lines is not None:
            await self._products(ln.product_id for ln in data.lines)
            self._check_line_currency(po.currency, data.lines)
            new = build_lines(data.lines)
            for ln in new:
                ln.tenant_id = self._ctx.tenant_id
                ln.purchase_order_id = po.id
            lines = await self._r.purchase_order_lines.replace(po.id, new)
        self._reprice(po, lines)
        self._touch(po)
        await self._r.purchase_orders.flush()
        await self._r.purchase_orders.refresh(po)
        after = PurchaseOrderRead.model_validate(po).model_dump(mode="json")
        diff = changes_between(before, after)
        if data.lines is not None:
            diff["lines"] = {"changed": True}
        await self._log(
            action=AuditAction.UPDATE,
            subject_type=SUBJECT,
            subject_id=po.id,
            summary=f"Updated purchase order {po.ref}",
            event="purchase_order.updated",
            payload={"fields": sorted(diff)},
            changes=diff,
        )
        if acknowledged:
            await self._r.events.append(
                self._ctx,
                type="purchase_order.acknowledged",
                subject_type=SUBJECT,
                subject_id=po.id,
                payload={
                    "ref": po.ref,
                    "from": PurchaseOrderStatus.ISSUED.value,
                    "to": PurchaseOrderStatus.ACKNOWLEDGED.value,
                    "acknowledged_on": po.acknowledged_on.isoformat()
                    if po.acknowledged_on
                    else None,
                },
            )
        return await self.purchase_order_detail(po)

    async def transition(
        self,
        purchase_order_id: uuid.UUID,
        data: PurchaseOrderTransition,
        *,
        expected_version: int | None,
    ) -> PurchaseOrderDetail:
        po = await self._require(purchase_order_id, lock=True)
        self._ensure_live(po)
        if expected_version is not None:
            ensure_version(expected_version, po.version)
        current = PurchaseOrderStatus(po.status)
        ensure_transition(
            "purchase order", PURCHASE_ORDER_TRANSITIONS, current, data.to, reason=data.reason
        )
        po.status = data.to.value
        if data.reason:
            po.status_reason = data.reason
        self._touch(po)
        await self._log(
            action=AuditAction.UPDATE,
            subject_type=SUBJECT,
            subject_id=po.id,
            summary=f"Purchase order {po.ref}: {current.value} → {data.to.value}",
            event=f"purchase_order.{data.to.value}",
            payload={
                "ref": po.ref,
                "from": current.value,
                "to": data.to.value,
                "reason": data.reason,
            },
            changes={"status": {"from": current.value, "to": data.to.value}},
        )
        await self._r.purchase_orders.flush()
        await self._r.purchase_orders.refresh(po)
        return await self.purchase_order_detail(po)

    async def archive(self, purchase_order_id: uuid.UUID, *, expected_version: int | None) -> None:
        """A draft is archived; an issued order is cancelled with a reason instead (ADR 0089)."""
        po = await self._require(purchase_order_id, lock=True)
        await self._archive_record(
            po,
            subject_type=SUBJECT,
            kind="purchase order",
            draft=po.status == PurchaseOrderStatus.DRAFT.value,
            refused=copy.SALES["not_a_draft"].format(kind="purchase order"),
            dependents=[],
            expected_version=expected_version,
        )

    async def restore(self, purchase_order_id: uuid.UUID) -> PurchaseOrderDetail:
        """Bring an archived draft back, unless its order lines were ordered again meanwhile."""
        po = await self._require(purchase_order_id, lock=True)
        if po.archived_at is not None:
            lines = await self._r.purchase_order_lines.for_parent(po.id)
            sales_lines = [ln.sales_order_line_id for ln in lines if ln.sales_order_line_id]
            if await self._r.purchase_order_lines.ordered_sales_lines(sales_lines):
                raise ConflictError(
                    copy.SALES["lines_reordered"], details={"code": "lines_reordered"}
                )
        await self._restore_record(po, subject_type=SUBJECT, kind="purchase order")
        await self._r.purchase_orders.flush()
        await self._r.purchase_orders.refresh(po)
        return await self.purchase_order_detail(po)

    async def _require(self, purchase_order_id: uuid.UUID, *, lock: bool = False) -> PurchaseOrder:
        po = await self._r.purchase_orders.get_one(purchase_order_id, lock=lock)
        if po is None:
            raise NotFoundError(
                copy.ORDERS["purchase_order_not_found"],
                context={"purchase_order_id": str(purchase_order_id)},
            )
        return po

    async def _reads(self, rows: builtins.list[PurchaseOrder]) -> builtins.list[PurchaseOrderRead]:
        names = await self._names(r.supplier_id for r in rows)
        return [self.purchase_order_read(r, names) for r in rows]

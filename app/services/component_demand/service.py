"""Component demand (ADR 0731): open demand net of stock and open purchase orders, purchase orders
whose lines serve several sales orders, an order's procurement coverage and clearing review flags.

Demand rows are written once at confirmation (`hooks.py`); nothing here edits a row's quantities.
"""

from __future__ import annotations

import uuid
from collections import defaultdict
from collections.abc import Collection, Iterable, Mapping, Sequence
from decimal import Decimal

from app.core import clock, copy
from app.core.bom_constants import DEMAND_LINKED_EVENT, DEMAND_REVIEWED_EVENT, DemandReviewReason
from app.core.constants import AuditAction
from app.core.exceptions import ConflictError, NotFoundError, UnprocessableError
from app.core.order_constants import SalesOrderStatus
from app.core.tenancy import TenantContext
from app.models.component_demand import PurchaseOrderLineDemand
from app.repositories.activity import AuditRepository, EventRepository
from app.repositories.bom import BomRepository, ComponentFacts
from app.repositories.component_demand import (
    ComponentDemandRepository,
    DemandFact,
    DemandFilters,
)
from app.schemas.component_demand import (
    DemandComponentRead,
    DemandPage,
    DemandPurchaseOrderCreate,
    DemandPurchaseOrderResult,
    DemandReviewClear,
    DemandRowRead,
    DemandShareRead,
    SalesOrderProcurement,
)
from app.schemas.orders import PurchaseOrderCreate, PurchaseOrderLineIn
from app.services.component_demand.compute import (
    QTY,
    ZERO,
    OpenRow,
    coverage,
    open_quantity,
    suggest,
    walk_key,
)
from app.services.product_units import UnitConverter, UnitFacts, with_custom_units
from app.services.purchase_order_service import PurchaseOrderService

PURCHASABLE = frozenset(
    {SalesOrderStatus.CONFIRMED.value, SalesOrderStatus.PARTIALLY_SHIPPED.value}
)


async def converters(
    boms: BomRepository, products: Mapping[uuid.UUID, ComponentFacts]
) -> dict[uuid.UUID, UnitConverter]:
    """A unit converter per product: its typed conversions and the reference SI factors."""
    if not products:
        return {}
    reference = with_custom_units(
        {u.code: UnitFacts(u.code, u.kind, u.factor_to_base) for u in await boms.reference_units()},
        await boms.custom_units(),
    )
    rows = await boms.product_units(list(products))
    return {
        pid: UnitConverter(p.unit, {r.unit: r.factor for r in rows.get(pid, [])}, reference)
        for pid, p in products.items()
    }


def _is_open(fact: DemandFact) -> bool:
    return fact.sales_order_status in PURCHASABLE and not fact.sales_order_archived


class ComponentDemandService:
    def __init__(
        self,
        ctx: TenantContext,
        demand: ComponentDemandRepository,
        boms: BomRepository,
        audit: AuditRepository,
        events: EventRepository,
        purchase_orders: PurchaseOrderService,
        *,
        suppliers_visible: bool,
    ) -> None:
        self._ctx = ctx
        self._demand = demand
        self._boms = boms
        self._audit = audit
        self._events = events
        self._purchase_orders = purchase_orders
        self._suppliers_visible = suppliers_visible

    # ------------------------------------------------------------ reads

    async def open_demand(
        self,
        filters: DemandFilters,
        *,
        cursor: str | None = None,
        limit: int | None = None,
    ) -> DemandPage:
        if filters.sales_order_id is not None:
            await self._sales_order(filters.sales_order_id)
        components, next_cursor = await self._demand.component_page(
            filters, cursor=cursor, limit=limit
        )
        ids = [c.id for c in components]
        facts = await self._demand.open_facts(ids)
        plan = await self._plan(ids, facts)
        by_component: dict[uuid.UUID, list[DemandFact]] = defaultdict(list)
        for f in facts:
            by_component[f.row.component_product_id].append(f)
        suppliers = await self._preferred(ids)
        items: list[DemandComponentRead] = []
        for c in components:
            supply = plan[c.id]
            rows = [
                self._row_read(f, supply.suggested.get(f.row.id, ZERO))
                for f in sorted(by_component[c.id], key=lambda f: supply.order[f.row.id])
                if self._matches(f, filters)
            ]
            if not rows:
                continue
            items.append(
                DemandComponentRead(
                    component_product_id=c.id,
                    component_sku=c.sku,
                    component_name=c.name,
                    unit=c.unit,
                    available=supply.available,
                    on_order=supply.on_order,
                    open_qty=supply.open_qty,
                    suggested_qty=supply.suggested_qty,
                    preferred_supplier_id=suppliers.get(c.id),
                    rows=rows,
                )
            )
        return DemandPage(items=items, next_cursor=next_cursor)

    async def procurement(self, sales_order_id: uuid.UUID) -> SalesOrderProcurement:
        await self._sales_order(sales_order_id)
        facts = await self._demand.facts_for_order(sales_order_id)
        suggested = await self._suggestions(facts)
        rows = [self._row_read(f, suggested.get(f.row.id, ZERO)) for f in facts]
        return SalesOrderProcurement(
            sales_order_id=sales_order_id,
            coverage_pct=coverage((f.row.required_qty, f.covered) for f in facts),
            rows=rows,
        )

    # ------------------------------------------------------------ writes

    async def create_purchase_order(
        self, data: DemandPurchaseOrderCreate
    ) -> DemandPurchaseOrderResult:
        """One draft purchase order through `PurchaseOrderService.create`, then its shares. Every
        rule is checked before anything is written."""
        ids = [s.component_demand_id for ln in data.lines for s in ln.shares]
        if len(ids) != len(set(ids)):
            repeated = sorted({str(i) for i in ids if ids.count(i) > 1})
            raise UnprocessableError(
                copy.DEMAND["demand_repeated"],
                details={"code": "demand_repeated", "component_demand_ids": repeated},
            )
        facts = {f.row.id: f for f in await self._demand.facts_by_ids(ids, lock=True)}
        missing = [str(i) for i in ids if i not in facts]
        if missing:
            raise NotFoundError(
                copy.DEMAND["demand_not_found"],
                details={"code": "demand_not_found", "component_demand_ids": missing},
            )
        products = await self._boms.products([ln.product_id for ln in data.lines])
        for line_no, ln in enumerate(data.lines, start=1):
            product = products.get(ln.product_id)
            for share in ln.shares:
                if facts[share.component_demand_id].row.component_product_id != ln.product_id:
                    raise _line_error(
                        "share_product_mismatch",
                        line_no,
                        component_demand_id=str(share.component_demand_id),
                    )
            if product is not None and ln.unit != product.unit:
                raise _line_error(
                    "line_unit_not_component_unit",
                    line_no,
                    sku=product.sku,
                    unit=product.unit,
                    line_unit=ln.unit,
                )
            if sum((s.quantity for s in ln.shares), ZERO) > ln.quantity:
                raise _line_error("shares_exceed_line", line_no)
        entities = {f.row.entity_id for f in facts.values()}
        if len(entities) > 1:
            raise UnprocessableError(
                copy.DEMAND["demand_mixed_entities"], details={"code": "demand_mixed_entities"}
            )
        for f in facts.values():
            if not _is_open(f):
                raise ConflictError(
                    copy.DEMAND["demand_not_open"].format(ref=f.sales_order_ref),
                    details={
                        "code": "demand_not_open",
                        "component_demand_id": str(f.row.id),
                        "status": f.sales_order_status,
                    },
                )
        for line_no, ln in enumerate(data.lines, start=1):
            for share in ln.shares:
                f = facts[share.component_demand_id]
                left = open_quantity(f.row.required_qty, f.covered)
                if share.quantity > left:
                    raise ConflictError(
                        copy.DEMAND["share_exceeds_open"].format(
                            line_no=line_no,
                            quantity=_q(share.quantity),
                            open=_q(left),
                            unit=f.row.unit,
                            ref=f.sales_order_ref,
                        ),
                        details={
                            "code": "share_exceeds_open",
                            "line_no": line_no,
                            "component_demand_id": str(f.row.id),
                            "open_qty": _q(left),
                        },
                    )

        orders = sorted({f.row.sales_order_id for f in facts.values()}, key=str)
        po = await self._purchase_orders.create(
            PurchaseOrderCreate(
                supplier_id=data.supplier_id,
                sales_order_id=orders[0] if len(orders) == 1 else None,
                entity_id=next(iter(entities)) if entities else None,
                ship_to_location_id=data.ship_to_location_id,
                currency=data.currency,
                incoterm=data.incoterm,
                order_date=data.order_date,
                cargo_ready_date=data.cargo_ready_date,
                payment_terms=data.payment_terms,
                notes=data.notes,
                lines=[
                    PurchaseOrderLineIn(
                        product_id=ln.product_id,
                        description=ln.description
                        or (products[ln.product_id].name if ln.product_id in products else "-"),
                        quantity=ln.quantity,
                        unit=ln.unit,
                        unit_price=ln.unit_price,
                    )
                    for ln in data.lines
                ],
            )
        )
        line_ids = {ln.line_no: ln.id for ln in po.lines}
        shares = await self._demand.add_shares(
            [
                PurchaseOrderLineDemand(
                    tenant_id=self._ctx.tenant_id,
                    purchase_order_id=po.id,
                    purchase_order_line_id=line_ids[line_no],
                    component_demand_id=share.component_demand_id,
                    sales_order_id=facts[share.component_demand_id].row.sales_order_id,
                    quantity=share.quantity,
                    created_by=self._ctx.actor_id,
                    updated_by=self._ctx.actor_id,
                )
                for line_no, ln in enumerate(data.lines, start=1)
                for share in ln.shares
            ]
        )
        if shares:
            await self._audit.record(
                self._ctx,
                action=AuditAction.UPDATE,
                subject_type="purchase_order",
                subject_id=po.id,
                summary=copy.DEMAND["audit_linked"].format(ref=po.ref, shares=len(shares)),
                changes={"demand_shares": {"from": None, "to": len(shares)}},
            )
            await self._events.append(
                self._ctx,
                type=DEMAND_LINKED_EVENT,
                subject_type="purchase_order",
                subject_id=po.id,
                payload={
                    "purchase_order_id": str(po.id),
                    "shares": len(shares),
                    "sales_order_ids": [str(o) for o in orders],
                },
            )
        return DemandPurchaseOrderResult(
            purchase_order=po,
            shares=[
                DemandShareRead(
                    id=s.id,
                    purchase_order_line_id=s.purchase_order_line_id,
                    component_demand_id=s.component_demand_id,
                    sales_order_id=s.sales_order_id,
                    quantity=s.quantity,
                )
                for s in shares
            ],
        )

    async def clear_review(
        self, component_demand_id: uuid.UUID, data: DemandReviewClear
    ) -> DemandRowRead:
        row = await self._demand.get_for_update(component_demand_id)
        if row is None:
            raise NotFoundError(copy.DEMAND["not_found"])
        if not row.needs_review:
            raise ConflictError(
                copy.DEMAND["demand_not_flagged"], details={"code": "demand_not_flagged"}
            )
        reason = row.review_reason
        row.needs_review = False
        row.review_reason = None
        row.reviewed_at = clock.now()
        row.reviewed_by = self._ctx.actor_id
        await self._demand.flush()
        [fact] = await self._demand.facts_by_ids([row.id])
        component = (await self._demand.components([row.component_product_id])).get(
            row.component_product_id
        )
        await self._audit.record(
            self._ctx,
            action=AuditAction.UPDATE,
            subject_type="sales_order",
            subject_id=row.sales_order_id,
            summary=copy.DEMAND["audit_reviewed"].format(
                sku=component.sku if component else "-", ref=fact.sales_order_ref
            ),
            changes={
                "component_demand_id": {"from": None, "to": str(row.id)},
                "needs_review": {"from": True, "to": False},
                "review_reason": {"from": reason, "to": None},
                "review_note": {"from": None, "to": data.note or None},
            },
        )
        await self._events.append(
            self._ctx,
            type=DEMAND_REVIEWED_EVENT,
            subject_type="sales_order",
            subject_id=row.sales_order_id,
            payload={
                "component_demand_id": str(row.id),
                "sales_order_id": str(row.sales_order_id),
                "reason": reason,
            },
        )
        suggested = await self._suggestions([fact])
        return self._row_read(fact, suggested.get(row.id, ZERO))

    # ------------------------------------------------------------ helpers

    async def _sales_order(self, sales_order_id: uuid.UUID) -> None:
        if await self._demand.visible_sales_order(sales_order_id) is None:
            raise NotFoundError(
                copy.DEMAND["sales_order_not_found"],
                context={"sales_order_id": str(sales_order_id)},
            )

    @staticmethod
    def _matches(fact: DemandFact, filters: DemandFilters) -> bool:
        if filters.sales_order_id is not None and fact.row.sales_order_id != filters.sales_order_id:
            return False
        if filters.needs_review is not None and fact.row.needs_review != filters.needs_review:
            return False
        return filters.include_covered or fact.covered < fact.row.required_qty

    async def _suggestions(self, facts: Iterable[DemandFact]) -> dict[uuid.UUID, Decimal]:
        """Each row's suggestion, from the walk over all open rows of its component."""
        ids = {f.row.component_product_id for f in facts if _is_open(f)}
        if not ids:
            return {}
        plan = await self._plan(ids, await self._demand.open_facts(ids))
        out: dict[uuid.UUID, Decimal] = {}
        for supply in plan.values():
            out.update(supply.suggested)
        return out

    async def _plan(
        self, component_ids: Collection[uuid.UUID], facts: Sequence[DemandFact]
    ) -> dict[uuid.UUID, _Supply]:
        """Per component: available, on order, open and the suggestion walk (decision 6)."""
        if not component_ids:
            return {}
        products = await self._boms.products(list(component_ids))
        convert = await converters(self._boms, products)
        today = clock.now().date()
        available = _in_units(await self._demand.available(component_ids, today), products, convert)
        on_order = _in_units(await self._demand.on_order(component_ids), products, convert)
        rows: dict[uuid.UUID, list[OpenRow]] = defaultdict(list)
        for f in facts:
            rows[f.row.component_product_id].append(
                OpenRow(
                    id=f.row.id,
                    need_by=f.row.need_by,
                    created_at=f.row.created_at,
                    open_qty=open_quantity(f.row.required_qty, f.covered),
                )
            )
        out: dict[uuid.UUID, _Supply] = {}
        for cid in component_ids:
            have, coming = available.get(cid, ZERO), on_order.get(cid, ZERO)
            total, per_row = suggest(rows[cid], have, coming)
            ordered = sorted(rows[cid], key=walk_key)
            out[cid] = _Supply(
                available=have,
                on_order=coming,
                open_qty=sum((r.open_qty for r in rows[cid]), ZERO),
                suggested_qty=total,
                suggested=per_row,
                order={r.id: i for i, r in enumerate(ordered)},
            )
        return out

    async def _preferred(self, component_ids: Collection[uuid.UUID]) -> dict[uuid.UUID, uuid.UUID]:
        if not self._suppliers_visible:
            return {}
        suppliers = await self._demand.suppliers(component_ids)
        return {pid: s.supplier_id for pid, rows in suppliers.items() for s in rows if s.preferred}

    @staticmethod
    def _row_read(fact: DemandFact, suggested: Decimal) -> DemandRowRead:
        row = fact.row
        return DemandRowRead(
            id=row.id,
            sales_order_id=row.sales_order_id,
            sales_order_ref=fact.sales_order_ref,
            sales_order_line_id=row.sales_order_line_id,
            line_no=fact.line_no,
            product_id=row.product_id,
            product_sku=fact.product_sku,
            component_product_id=row.component_product_id,
            component_sku=fact.component_sku,
            component_name=fact.component_name,
            bom_id=row.bom_id,
            bom_revision=row.bom_revision,
            required_qty=row.required_qty,
            covered_qty=fact.covered,
            open_qty=open_quantity(row.required_qty, fact.covered),
            suggested_qty=suggested if _is_open(fact) else ZERO,
            unit=row.unit,
            need_by=row.need_by,
            needs_review=row.needs_review,
            review_reason=DemandReviewReason(row.review_reason) if row.review_reason else None,
            reviewed_at=row.reviewed_at,
        )


class _Supply:
    __slots__ = ("available", "on_order", "open_qty", "order", "suggested", "suggested_qty")

    def __init__(
        self,
        *,
        available: Decimal,
        on_order: Decimal,
        open_qty: Decimal,
        suggested_qty: Decimal,
        suggested: dict[uuid.UUID, Decimal],
        order: dict[uuid.UUID, int],
    ) -> None:
        self.available = available
        self.on_order = on_order
        self.open_qty = open_qty
        self.suggested_qty = suggested_qty
        self.suggested = suggested
        self.order = order


def _in_units(
    rows: Iterable[tuple[uuid.UUID, str, Decimal]],
    products: Mapping[uuid.UUID, ComponentFacts],
    convert: Mapping[uuid.UUID, UnitConverter],
) -> dict[uuid.UUID, Decimal]:
    """Quantities per product in its own unit; units that don't convert are skipped."""
    out: dict[uuid.UUID, Decimal] = defaultdict(lambda: ZERO)
    for pid, unit, qty in rows:
        product = products.get(pid)
        if product is None:
            continue
        converted = convert[pid].convert(qty, unit, product.unit)
        if converted is None:
            continue
        out[pid] += converted
    return {pid: q.quantize(QTY) for pid, q in out.items()}


def _q(value: Decimal) -> str:
    return format(value.quantize(QTY), "f")


def _line_error(code: str, line_no: int, **details: object) -> UnprocessableError:
    return UnprocessableError(
        copy.DEMAND[code].format(line_no=line_no, **details),
        details={"code": code, "line_no": line_no, **details},
    )


__all__ = ["ComponentDemandService", "DemandFilters", "converters"]

"""Component demand from domain events (ADR 0076, ADR 0731), in the writer's transaction.

- `component_demand.explode` on `sales_order.confirmed`: each line whose product has an active BOM
  gets one demand row per BOM line (one level), with scrap and need-by. Running twice adds nothing.
- `component_demand.flags` on BOM revisions/retirements and order amendments/line cancellations:
  the affected rows are flagged for review. No row's quantities, share or purchase order change.

Both write no audit or event of their own: they are system effects of audited events. A failing
hook is logged and undone in its savepoint, never the confirmation (ADR 0076).
"""

from __future__ import annotations

import uuid
from typing import Any, Final

from app.core.bom_constants import BOM_RETIRED_EVENT, BOM_REVISED_EVENT, DemandReviewReason
from app.core.logging import get_logger
from app.core.tenancy import TenantContext
from app.models.audit import DomainEvent
from app.repositories import event_hooks
from app.repositories.bom import BomRepository
from app.repositories.component_demand import ComponentDemandRepository
from app.repositories.event_hooks import HookScope
from app.services.component_demand.compute import (
    SupplierLead,
    lead_time,
    need_by,
    required_quantity,
    stored_order_qty,
    stored_per_unit,
)
from app.services.component_demand.service import converters

log = get_logger("component_demand")

EXPLODE_HOOK: Final = "component_demand.explode"
FLAGS_HOOK: Final = "component_demand.flags"
CONFIRMED: Final = "sales_order.confirmed"
AMENDED: Final = "sales_order.amended"
LINE_CANCELLED: Final = "sales_order.line_cancelled"
EXPLODE_TYPES: Final = frozenset({CONFIRMED})
FLAG_TYPES: Final = frozenset({BOM_REVISED_EVENT, BOM_RETIRED_EVENT, AMENDED, LINE_CANCELLED})


async def explode(scope: HookScope, ctx: TenantContext, event: DomainEvent) -> None:
    if event.subject_id is None:
        return
    demand = scope.repo(ComponentDemandRepository)
    boms = scope.repo(BomRepository)
    so = await demand.sales_order(event.subject_id)
    if so is None:
        return
    lines = await demand.sales_lines(so.id)
    active = await boms.active_for([ln.product_id for ln in lines])
    if not active:
        return
    ids = set(active) | {bl.component_product_id for b in active.values() for bl in b.lines}
    products = await boms.products(list(ids))
    convert = await converters(boms, products)
    components = {bl.component_product_id for b in active.values() for bl in b.lines}
    suppliers = await demand.suppliers(components)
    rows: list[dict[str, Any]] = []
    for ln in lines:
        bom = active.get(ln.product_id)
        finished = products.get(ln.product_id)
        if bom is None or finished is None:
            continue
        left = ln.quantity - ln.cancelled_qty - ln.opening_shipped_qty
        if left <= 0:
            continue
        order_qty = convert[ln.product_id].convert(left, ln.unit, finished.unit)
        if order_qty is None:
            log.warning(
                "bom_demand_unit_skipped",
                sales_order_id=str(so.id),
                line_no=ln.line_no,
                unit=ln.unit,
                product_unit=finished.unit,
            )
            continue
        stored_qty = stored_order_qty(order_qty)
        for bl in bom.lines:
            component = products.get(bl.component_product_id)
            if component is None:
                continue
            per_unit = convert[component.id].convert(bl.quantity, bl.unit, component.unit)
            if per_unit is None:
                log.warning(
                    "bom_demand_unit_skipped",
                    sales_order_id=str(so.id),
                    line_no=ln.line_no,
                    unit=bl.unit,
                    product_unit=component.unit,
                )
                continue
            stored_unit = stored_per_unit(per_unit)
            lead = lead_time(
                SupplierLead(s.preferred, s.lead_time_days) for s in suppliers.get(component.id, [])
            )
            rows.append(
                {
                    "tenant_id": ctx.tenant_id,
                    "entity_id": so.entity_id,
                    "sales_order_id": so.id,
                    "sales_order_line_id": ln.id,
                    "product_id": ln.product_id,
                    "component_product_id": component.id,
                    "bom_id": bom.bom.id,
                    "bom_revision": bom.bom.revision,
                    "quantity_per_unit": stored_unit,
                    "scrap_pct": bl.scrap_pct,
                    "order_qty": stored_qty,
                    # From the stored values, so the row reproduces its own figure.
                    "required_qty": required_quantity(stored_unit, stored_qty, bl.scrap_pct),
                    "unit": component.unit,
                    "need_by": need_by(so.latest_ship_date, lead),
                    "lead_time_days": lead,
                }
            )
    await demand.insert_many(rows)


async def flag(scope: HookScope, ctx: TenantContext, event: DomainEvent) -> None:
    demand = scope.repo(ComponentDemandRepository)
    payload = event.payload or {}
    if event.type in (BOM_REVISED_EVENT, BOM_RETIRED_EVENT):
        product_id = _uuid(payload.get("product_id")) or event.subject_id
        if product_id is None:
            return
        if event.type == BOM_REVISED_EVENT:
            await demand.flag_product(
                product_id,
                DemandReviewReason.BOM_REVISED,
                except_bom_id=_uuid(payload.get("bom_id")),
            )
        else:
            await demand.flag_product(product_id, DemandReviewReason.BOM_RETIRED)
    elif event.subject_id is not None:
        await demand.flag_order(event.subject_id, DemandReviewReason.ORDER_CHANGED)


def _uuid(value: object) -> uuid.UUID | None:
    try:
        return uuid.UUID(str(value)) if value is not None else None
    except ValueError:
        return None


def install() -> None:
    """Called at app and worker start-up (idempotent)."""
    event_hooks.register(EXPLODE_HOOK, EXPLODE_TYPES, explode)
    event_hooks.register(FLAGS_HOOK, FLAG_TYPES, flag)

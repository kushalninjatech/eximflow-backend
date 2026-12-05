"""Lots, the stock ledger, allocations, stock views, FEFO suggestions (STK-01/02/03, ADR 0140) and
the purchasing settings (ADR 0141 §5).

Every change to a lot's quantities happens under the lot's row lock and appends a movement, so on
hand never goes below zero and allocated never exceeds on hand (CHECKs back this up).
"""

from __future__ import annotations

import builtins
import uuid
from dataclasses import dataclass
from datetime import date, timedelta
from decimal import Decimal

from app.core import clock, copy
from app.core.buying_constants import (
    AllocationStatus,
    AllocationTarget,
    LotSource,
    LotStatus,
    ManualMovementKind,
    MovementKind,
    ReceiptDestination,
    StockGroupBy,
)
from app.core.constants import AuditAction
from app.core.exceptions import ConflictError, NotFoundError, UnprocessableError
from app.core.http import ensure_version
from app.core.order_constants import SalesOrderStatus
from app.core.shipment_constants import TERMINAL_STATUSES
from app.models.buying import Lot, LotAllocation
from app.repositories.buying import LotFilters, ProductFacts
from app.schemas.buying import (
    FefoLotRead,
    FefoSkipRead,
    FefoSuggestion,
    LotAllocationCreate,
    LotAllocationRead,
    LotCreate,
    LotDetail,
    LotMovementCreate,
    LotRead,
    LotUpdate,
    PurchasingSettingsRead,
    PurchasingSettingsUpdate,
    StockRowRead,
)
from app.schemas.pagination import Page
from app.services.buying.fefo import FefoCandidate, plan_fefo
from app.services.buying.quantities import expiry_state
from app.services.buying.support import (
    LOT,
    MOVEMENTS_SHOWN,
    BuyingBase,
    fmt,
    lot_available,
    movement_read,
    schedule_expiry,
    today,
)
from app.services.product_units import UnitConverter

CLOSED_ORDERS = frozenset(
    {
        SalesOrderStatus.SHIPPED.value,
        SalesOrderStatus.CLOSED.value,
        SalesOrderStatus.CANCELLED.value,
    }
)
LIVE_LOT_STATUSES = (LotStatus.AVAILABLE.value, LotStatus.ON_HOLD.value)


@dataclass(frozen=True)
class _Target:
    """What an allocation reserves stock for: one order line or one shipment line."""

    kind: AllocationTarget
    ref: str
    product_id: uuid.UUID | None
    # What the line needs, in its own unit.
    needed: Decimal
    unit: str
    sales_order_id: uuid.UUID | None = None
    sales_order_line_id: uuid.UUID | None = None
    shipment_id: uuid.UUID | None = None
    shipment_line_id: uuid.UUID | None = None


def _lot_err(key: str, lot: Lot, **extra: str) -> ConflictError:
    return ConflictError(
        copy.BUYING[key].format(ref=lot.ref, **extra), details={"code": key, "lot": lot.ref}
    )


class StockService(BuyingBase):
    # ------------------------------------------------------------ lots: reads

    async def list_lots(
        self,
        *,
        product_id: uuid.UUID | None = None,
        location_id: uuid.UUID | None = None,
        container_id: uuid.UUID | None = None,
        goods_receipt_id: uuid.UUID | None = None,
        supplier_id: uuid.UUID | None = None,
        statuses: builtins.list[LotStatus] | None = None,
        expiring_within_days: int | None = None,
        with_stock: bool = False,
        q: str | None = None,
        cursor: str | None = None,
        limit: int | None = None,
    ) -> Page[LotRead]:
        rows, next_cursor = await self._r.lots.search(
            LotFilters(
                product_id=product_id,
                place_id=container_id or location_id,
                goods_receipt_id=goods_receipt_id,
                supplier_id=supplier_id,
                statuses=tuple(s.value for s in statuses) if statuses else LIVE_LOT_STATUSES,
                expiring_by=(
                    today() + timedelta(days=expiring_within_days)
                    if expiring_within_days is not None
                    else None
                ),
                with_stock_only=with_stock,
                q=q,
            ),
            cursor=cursor,
            limit=limit,
        )
        return Page(items=await self._lot_reads(rows), next_cursor=next_cursor)

    async def get_lot(self, lot_id: uuid.UUID) -> LotDetail:
        return await self._detail(await self._require(lot_id))

    # ------------------------------------------------------------ lots: opening stock and edits

    async def create_lot(self, data: LotCreate) -> LotDetail:
        """Opening stock (or stock found in a count), recorded by hand with a reason."""
        products = await self._r.lookups.products([data.product_id])
        product = products.get(data.product_id)
        if product is None or product.archived:
            raise UnprocessableError(
                copy.BUYING["product_not_found"], details={"code": "product_not_found"}
            )
        if (
            data.supplier_id is not None
            and await self._r.lookups.live_party(data.supplier_id) is None
        ):
            raise UnprocessableError(
                copy.BUYING["supplier_not_found"], details={"code": "supplier_not_found"}
            )
        if data.destination is ReceiptDestination.CONTAINER:
            assert data.container_id is not None
            container = await self._r.lookups.container(data.container_id)
            if (
                container is None
                or not container.live
                or container.shipment_status in {s.value for s in TERMINAL_STATUSES}
            ):
                raise UnprocessableError(
                    copy.BUYING["container_not_found"], details={"code": "container_not_found"}
                )
        # Opening stock belongs to its location's entity (ADR 0130).
        entity_id = (
            await self._live_location(data.location_id, entity_id=None)
            if data.location_id is not None
            else None
        )
        converter = (await self._converters(products))[product.id]
        quantity = self._convert(data.quantity, data.unit or product.unit, product.unit, converter)
        lot = await self._r.lots.add(
            Lot(
                tenant_id=self._ctx.tenant_id,
                entity_id=entity_id,
                ref=await self._numbering.next("lot", entity_id=entity_id),
                product_id=product.id,
                unit=product.unit,
                status=LotStatus.AVAILABLE.value,
                source=LotSource.OPENING.value,
                batch_number=data.batch_number,
                manufactured_on=data.manufactured_on,
                expires_on=data.expires_on,
                origin_country=data.origin_country,
                supplier_id=data.supplier_id,
                destination=data.destination.value,
                location_id=data.location_id,
                location_label=data.location_label,
                container_id=data.container_id,
                received_qty=quantity,
                on_hand_qty=quantity,
                allocated_qty=Decimal(0),
                unit_cost=data.unit_cost,
                cost_currency=data.cost_currency,
                notes=data.notes,
                created_by=self._ctx.actor_id,
                updated_by=self._ctx.actor_id,
            )
        )
        await self._movement(
            lot,
            kind=MovementKind.OPENING.value,
            quantity=quantity,
            occurred_on=today(),
            reason=data.reason,
        )
        settings = await self._settings()
        await schedule_expiry(self._r.timers, self._ctx, lot, alert_days=settings.expiry_alert_days)
        await self._log(
            action=AuditAction.CREATE,
            subject_type=LOT,
            subject_id=lot.id,
            summary=copy.BUYING["lot_created"].format(
                ref=lot.ref, quantity=fmt(quantity), unit=lot.unit
            ),
            event="lot.created",
            payload={
                "ref": lot.ref,
                "product_id": str(lot.product_id),
                "quantity": fmt(quantity),
                "unit": lot.unit,
                "reason": data.reason,
            },
            changes={"on_hand_qty": {"from": None, "to": fmt(quantity)}},
        )
        return await self._detail(lot)

    async def update_lot(
        self, lot_id: uuid.UUID, data: LotUpdate, *, expected_version: int
    ) -> LotDetail:
        lot = await self._require(lot_id, lock=True)
        if lot.status == LotStatus.REVERSED.value:
            raise _lot_err("lot_reversed", lot)
        ensure_version(expected_version, lot.version)
        values = data.model_dump(exclude_unset=True)
        status = values.pop("status", None)
        hold_reason = values.pop("hold_reason", None)
        changes: dict[str, dict[str, object]] = {}
        for field, value in values.items():
            old = getattr(lot, field)
            if old != value:
                changes[field] = {"from": _json(old), "to": _json(value)}
                setattr(lot, field, value)
        if (
            lot.manufactured_on is not None
            and lot.expires_on is not None
            and lot.manufactured_on > lot.expires_on
        ):
            raise UnprocessableError(
                copy.BUYING["dates_in_order"], details={"code": "dates_in_order"}
            )
        new_status = LotStatus(status) if status is not None else LotStatus(lot.status)
        if new_status is LotStatus.ON_HOLD:
            reason = hold_reason or (lot.hold_reason if lot.status == new_status.value else None)
            if reason is None:
                raise UnprocessableError(
                    copy.BUYING["hold_reason"], details={"code": "hold_reason"}
                )
            if reason != lot.hold_reason:
                changes["hold_reason"] = {"from": lot.hold_reason, "to": reason}
            lot.hold_reason = reason
        elif lot.hold_reason is not None:
            changes["hold_reason"] = {"from": lot.hold_reason, "to": None}
            lot.hold_reason = None
        if new_status.value != lot.status:
            changes["status"] = {"from": lot.status, "to": new_status.value}
            lot.status = new_status.value
        if changes:
            self._touch(lot)
            if "expires_on" in changes:
                settings = await self._settings()
                await schedule_expiry(
                    self._r.timers, self._ctx, lot, alert_days=settings.expiry_alert_days
                )
            await self._r.lots.flush()
            await self._log(
                action=AuditAction.UPDATE,
                subject_type=LOT,
                subject_id=lot.id,
                summary=copy.BUYING["lot_updated"].format(ref=lot.ref),
                event="lot.on_hold"
                if changes.get("status", {}).get("to") == LotStatus.ON_HOLD.value
                else "lot.updated",
                payload={"ref": lot.ref, "fields": sorted(changes)},
                changes=changes,
            )
            await self._r.lots.refresh(lot)
        return await self._detail(lot)

    # ------------------------------------------------------------ allocations (STK-03)

    async def allocate(
        self, lot_id: uuid.UUID, data: LotAllocationCreate, *, expected_version: int | None
    ) -> LotDetail:
        lot = await self._require(lot_id, lock=True)
        if expected_version is not None:
            ensure_version(expected_version, lot.version)
        self._ensure_usable(lot)
        target = await self._target(data)
        products = await self._r.lookups.products([lot.product_id])
        if target.product_id != lot.product_id:
            name = products[lot.product_id].name if lot.product_id in products else lot.ref
            raise UnprocessableError(
                copy.BUYING["product_mismatch"].format(lot_product=name),
                details={"code": "product_mismatch"},
            )
        converter = (await self._converters(products))[lot.product_id]
        unit = data.unit or target.unit
        quantity = self._convert(data.quantity, unit, lot.unit, converter)
        free = lot_available(lot, today())
        if quantity > free:
            raise ConflictError(
                copy.BUYING["insufficient_stock"].format(
                    ref=lot.ref, available=fmt(free), unit=lot.unit
                ),
                details={
                    "code": "insufficient_stock",
                    "available": fmt(free),
                    "unit": lot.unit,
                },
            )
        await self._ensure_not_over(target, quantity, lot, converter)
        allocation = await self._r.allocations.add(
            LotAllocation(
                tenant_id=self._ctx.tenant_id,
                lot_id=lot.id,
                product_id=lot.product_id,
                target=target.kind.value,
                sales_order_id=target.sales_order_id,
                sales_order_line_id=target.sales_order_line_id,
                shipment_id=target.shipment_id,
                shipment_line_id=target.shipment_line_id,
                target_ref=target.ref,
                quantity=quantity,
                issued_qty=Decimal(0),
                entered_qty=data.quantity,
                entered_unit=unit,
                status=AllocationStatus.ACTIVE.value,
                note=data.note,
                created_by=self._ctx.actor_id,
                updated_by=self._ctx.actor_id,
            )
        )
        before = lot.allocated_qty
        lot.allocated_qty += quantity
        self._touch(lot)
        await self._r.lots.flush()
        await self._log(
            action=AuditAction.UPDATE,
            subject_type=LOT,
            subject_id=lot.id,
            summary=copy.BUYING["allocated"].format(
                ref=lot.ref, quantity=fmt(quantity), unit=lot.unit, target=target.ref
            ),
            event="lot.allocated",
            payload={
                "ref": lot.ref,
                "allocation_id": str(allocation.id),
                "target": target.kind.value,
                "target_ref": target.ref,
                "quantity": fmt(quantity),
                "unit": lot.unit,
            },
            changes={"allocated_qty": {"from": fmt(before), "to": fmt(lot.allocated_qty)}},
        )
        await self._r.lots.refresh(lot)
        return await self._detail(lot)

    async def release(
        self,
        lot_id: uuid.UUID,
        allocation_id: uuid.UUID,
        *,
        reason: str | None,
        expected_version: int | None,
    ) -> LotDetail:
        lot = await self._require(lot_id, lock=True)
        if expected_version is not None:
            ensure_version(expected_version, lot.version)
        allocation = await self._r.allocations.get_on_lot(lot.id, allocation_id)
        if allocation is None:
            raise NotFoundError(
                copy.BUYING["allocation_not_found"],
                context={"allocation_id": str(allocation_id)},
            )
        if allocation.status != AllocationStatus.ACTIVE.value:
            raise ConflictError(
                copy.BUYING["allocation_not_active"], details={"code": "allocation_not_active"}
            )
        remaining = allocation.quantity - allocation.issued_qty
        allocation.status = AllocationStatus.RELEASED.value
        allocation.released_at = clock.now()
        allocation.released_by = self._ctx.actor_id
        allocation.release_reason = reason
        allocation.updated_by = self._ctx.actor_id
        before = lot.allocated_qty
        lot.allocated_qty -= remaining
        self._touch(lot)
        await self._r.lots.flush()
        await self._log(
            action=AuditAction.UPDATE,
            subject_type=LOT,
            subject_id=lot.id,
            summary=copy.BUYING["released"].format(ref=lot.ref, target=allocation.target_ref),
            event="lot.allocation_released",
            payload={
                "ref": lot.ref,
                "allocation_id": str(allocation.id),
                "target_ref": allocation.target_ref,
                "quantity": fmt(remaining),
                "unit": lot.unit,
                "reason": reason,
            },
            changes={"allocated_qty": {"from": fmt(before), "to": fmt(lot.allocated_qty)}},
        )
        await self._r.lots.refresh(lot)
        return await self._detail(lot)

    async def _target(self, data: LotAllocationCreate) -> _Target:
        if data.sales_order_line_id is not None:
            ref = await self._r.lookups.sales_order_line(data.sales_order_line_id)
            if ref is None:
                raise UnprocessableError(
                    copy.BUYING["order_line_not_found"], details={"code": "order_line_not_found"}
                )
            if ref.order_archived or ref.order_status in CLOSED_ORDERS:
                raise ConflictError(
                    copy.BUYING["order_not_open"],
                    details={"code": "order_not_open", "status": ref.order_status},
                )
            line = ref.line
            return _Target(
                kind=AllocationTarget.SALES_ORDER_LINE,
                ref=f"{ref.order_ref} · line {line.line_no}",
                product_id=line.product_id,
                needed=line.quantity - line.cancelled_qty,
                unit=line.unit,
                sales_order_id=ref.order_id,
                sales_order_line_id=line.id,
            )
        assert data.shipment_line_id is not None
        found = await self._r.lookups.shipment_line(data.shipment_line_id)
        if found is None or found.shipment_archived:
            raise UnprocessableError(
                copy.BUYING["shipment_line_not_found"],
                details={"code": "shipment_line_not_found"},
            )
        if found.shipment_status in {s.value for s in TERMINAL_STATUSES}:
            raise ConflictError(
                copy.BUYING["shipment_not_open"],
                details={"code": "shipment_not_open", "status": found.shipment_status},
            )
        sline = found.line
        return _Target(
            kind=AllocationTarget.SHIPMENT_LINE,
            ref=f"{found.shipment_ref} · line {sline.line_no}",
            product_id=sline.product_id,
            needed=sline.quantity,
            unit=sline.quantity_unit,
            shipment_id=found.shipment_id,
            shipment_line_id=sline.id,
        )

    async def _ensure_not_over(
        self, target: _Target, quantity: Decimal, lot: Lot, converter: UnitConverter
    ) -> None:
        """Never reserve more than the line still needs, counted over every lot (in the lot's
        unit, at full precision: a comparison, nothing stored)."""
        needed = converter.convert(target.needed, target.unit, lot.unit)
        if needed is None:
            raise UnprocessableError(
                copy.BUYING["target_unit"].format(unit=target.unit, lot_unit=lot.unit),
                details={"code": "target_unit"},
            )
        existing = await self._r.allocations.active_for_target(
            sales_order_line_id=target.sales_order_line_id,
            shipment_line_id=target.shipment_line_id,
        )
        allocated = Decimal(0)
        for a in existing:
            converted = converter.convert(a.quantity, a.unit, lot.unit)
            allocated += converted if converted is not None else Decimal(0)
        if allocated + quantity > needed:
            raise ConflictError(
                copy.BUYING["over_allocation"].format(
                    needed=fmt(needed), allocated=fmt(allocated), unit=lot.unit
                ),
                details={
                    "code": "over_allocation",
                    "needed": fmt(needed),
                    "allocated": fmt(allocated),
                    "unit": lot.unit,
                },
            )

    # ------------------------------------------------------------ movements

    async def move(
        self, lot_id: uuid.UUID, data: LotMovementCreate, *, expected_version: int | None
    ) -> LotDetail:
        """Issue (optionally against an allocation), adjust or write off stock by hand."""
        lot = await self._require(lot_id, lock=True)
        if expected_version is not None:
            ensure_version(expected_version, lot.version)
        if lot.status == LotStatus.REVERSED.value:
            raise _lot_err("lot_reversed", lot)
        kind = data.kind
        if data.quantity == 0 or (kind is not ManualMovementKind.ADJUSTMENT and data.quantity < 0):
            raise UnprocessableError(
                copy.BUYING["movement_quantity"], details={"code": "movement_quantity"}
            )
        if data.allocation_id is not None and kind is not ManualMovementKind.ISSUE:
            raise UnprocessableError(
                copy.BUYING["allocation_for_issue"], details={"code": "allocation_for_issue"}
            )
        on = data.occurred_on or today()
        if on > today():
            raise UnprocessableError(copy.BUYING["future_date"], details={"code": "future_date"})
        products = await self._r.lookups.products([lot.product_id])
        converter = (await self._converters(products))[lot.product_id]
        size = self._convert(abs(data.quantity), data.unit or lot.unit, lot.unit, converter)
        free = lot.on_hand_qty - lot.allocated_qty
        allocation: LotAllocation | None = None
        if kind is ManualMovementKind.ISSUE:
            self._ensure_usable(lot)
            if data.allocation_id is not None:
                allocation = await self._r.allocations.get_on_lot(lot.id, data.allocation_id)
                if allocation is None:
                    raise NotFoundError(
                        copy.BUYING["allocation_not_found"],
                        context={"allocation_id": str(data.allocation_id)},
                    )
                if allocation.status != AllocationStatus.ACTIVE.value:
                    raise ConflictError(
                        copy.BUYING["allocation_not_active"],
                        details={"code": "allocation_not_active"},
                    )
                remaining = allocation.quantity - allocation.issued_qty
                if size > remaining:
                    raise ConflictError(
                        copy.BUYING["allocation_too_large"].format(
                            remaining=fmt(remaining), unit=lot.unit
                        ),
                        details={"code": "allocation_too_large", "remaining": fmt(remaining)},
                    )
                allocation.issued_qty += size
                allocation.updated_by = self._ctx.actor_id
                if allocation.issued_qty == allocation.quantity:
                    allocation.status = AllocationStatus.CONSUMED.value
                lot.allocated_qty -= size
            elif size > free:
                raise self._negative(lot, free)
            delta = -size
        elif kind is ManualMovementKind.WRITE_OFF:
            if size > free:
                raise self._negative(lot, free)
            delta = -size
        else:
            delta = size if data.quantity > 0 else -size
            if delta < 0 and size > free:
                raise self._negative(lot, free)
        before = lot.on_hand_qty
        lot.on_hand_qty += delta
        self._touch(lot)
        await self._r.lots.flush()
        await self._movement(
            lot,
            kind=MovementKind(kind.value).value,
            quantity=delta,
            occurred_on=on,
            reason=data.reason,
            reference=data.reference,
            allocation_id=allocation.id if allocation is not None else None,
        )
        await self._log(
            action=AuditAction.UPDATE,
            subject_type=LOT,
            subject_id=lot.id,
            summary=copy.BUYING["moved"].format(
                ref=lot.ref,
                kind=copy.MOVEMENT_LABELS[kind.value].lower(),
                quantity=fmt(delta),
                unit=lot.unit,
            ),
            event=f"lot.{kind.value}",
            payload={
                "ref": lot.ref,
                "kind": kind.value,
                "quantity": fmt(delta),
                "unit": lot.unit,
                "allocation_id": str(allocation.id) if allocation is not None else None,
                "reason": data.reason,
            },
            changes={"on_hand_qty": {"from": fmt(before), "to": fmt(lot.on_hand_qty)}},
        )
        await self._r.lots.refresh(lot)
        return await self._detail(lot)

    @staticmethod
    def _negative(lot: Lot, free: Decimal) -> ConflictError:
        return ConflictError(
            copy.BUYING["negative_stock"].format(ref=lot.ref, available=fmt(free), unit=lot.unit),
            details={"code": "insufficient_stock", "available": fmt(free), "unit": lot.unit},
        )

    @staticmethod
    def _ensure_usable(lot: Lot) -> None:
        """Allocation and issue need an available lot that hasn't expired."""
        if lot.status == LotStatus.REVERSED.value:
            raise _lot_err("lot_reversed", lot)
        if lot.status == LotStatus.ON_HOLD.value:
            raise ConflictError(
                copy.BUYING["lot_on_hold"].format(ref=lot.ref, reason=lot.hold_reason or ""),
                details={"code": "lot_on_hold", "lot": lot.ref},
            )
        if lot.expires_on is not None and today() > lot.expires_on:
            raise ConflictError(
                copy.BUYING["lot_expired"].format(
                    ref=lot.ref, date=lot.expires_on.strftime("%d %b %Y")
                ),
                details={"code": "lot_expired", "lot": lot.ref},
            )

    # ------------------------------------------------------------ stock and FEFO

    async def stock(
        self,
        *,
        group_by: StockGroupBy = StockGroupBy.PRODUCT,
        product_id: uuid.UUID | None = None,
        location_id: uuid.UUID | None = None,
        container_id: uuid.UUID | None = None,
        expiring_within_days: int | None = None,
        include_empty: bool = False,
        cursor: str | None = None,
        limit: int | None = None,
    ) -> Page[StockRowRead]:
        on = today()
        rows, next_cursor = await self._r.lots.stock(
            group_by.value,
            LotFilters(
                product_id=product_id,
                place_id=container_id or location_id,
                expiring_by=(
                    on + timedelta(days=expiring_within_days)
                    if expiring_within_days is not None
                    else None
                ),
                with_stock_only=not include_empty,
            ),
            today=on,
            cursor=cursor,
            limit=limit,
        )
        settings = await self._settings()
        products = await self._r.lookups.products(list({r.product_id for r in rows}))
        items: list[StockRowRead] = []
        for r in rows:
            product = products.get(r.product_id)
            lot = r.lot
            items.append(
                StockRowRead(
                    product_id=r.product_id,
                    product_sku=product.sku if product else None,
                    product_name=product.name if product else None,
                    unit=r.unit,
                    destination=ReceiptDestination(r.destination) if r.destination else None,
                    location_id=r.location_id,
                    container_id=r.container_id,
                    lot_id=lot.id if lot else None,
                    lot_ref=lot.ref if lot else None,
                    batch_number=lot.batch_number if lot else None,
                    lot_status=LotStatus(lot.status) if lot else None,
                    expires_on=r.earliest_expiry,
                    expiry_state=expiry_state(r.earliest_expiry, on, settings.expiry_alert_days),
                    lots=r.lots,
                    on_hand=r.on_hand,
                    allocated=r.allocated,
                    available=r.available,
                    blocked=r.on_hand - r.allocated - r.available,
                )
            )
        return Page(items=items, next_cursor=next_cursor)

    async def fefo(
        self,
        *,
        product_id: uuid.UUID,
        quantity: Decimal,
        unit: str | None = None,
        location_id: uuid.UUID | None = None,
        container_id: uuid.UUID | None = None,
        min_expiry: date | None = None,
    ) -> FefoSuggestion:
        """Which lots to take `quantity` from, oldest expiry first (a suggestion only)."""
        products = await self._r.lookups.products([product_id])
        product: ProductFacts | None = products.get(product_id)
        if product is None:
            raise UnprocessableError(
                copy.BUYING["product_not_found"], details={"code": "product_not_found"}
            )
        if quantity <= 0:
            raise UnprocessableError(copy.BUYING["fefo_quantity"], details={"code": "quantity"})
        converter = (await self._converters(products))[product_id]
        requested_unit = unit or product.unit
        needed = self._convert(quantity, requested_unit, product.unit, converter)
        lots = await self._r.lots.fefo_candidates(product_id, container_id or location_id)
        by_id = {lot.id: lot for lot in lots}
        plan = plan_fefo(
            [
                FefoCandidate(
                    lot_id=lot.id,
                    ref=lot.ref,
                    expires_on=lot.expires_on,
                    manufactured_on=lot.manufactured_on,
                    received_at=lot.created_at,
                    free=lot.on_hand_qty - lot.allocated_qty,
                    held=lot.status == LotStatus.ON_HOLD.value,
                )
                for lot in lots
                # Lots of another unit (the product's unit changed since) aren't comparable.
                if lot.unit == product.unit
            ],
            needed,
            today=today(),
            min_expiry=min_expiry,
        )
        return FefoSuggestion(
            product_id=product_id,
            unit=product.unit,
            requested_quantity=quantity,
            requested_unit=requested_unit,
            quantity=needed,
            covered=plan.covered,
            shortfall=plan.shortfall,
            lots=[
                FefoLotRead(
                    lot_id=p.lot_id,
                    ref=p.ref,
                    batch_number=by_id[p.lot_id].batch_number,
                    expires_on=by_id[p.lot_id].expires_on,
                    manufactured_on=by_id[p.lot_id].manufactured_on,
                    free=by_id[p.lot_id].on_hand_qty - by_id[p.lot_id].allocated_qty,
                    take=p.quantity,
                )
                for p in plan.picks
            ],
            skipped=[
                FefoSkipRead(
                    lot_id=s.lot_id,
                    ref=s.ref,
                    reason=s.reason.value,
                    reason_label=copy.FEFO_SKIP_LABELS[s.reason.value],
                )
                for s in plan.skipped
            ],
        )

    # ------------------------------------------------------------ helpers

    async def _require(self, lot_id: uuid.UUID, *, lock: bool = False) -> Lot:
        lot = await self._r.lots.get_one(lot_id, lock=lock)
        if lot is None:
            raise NotFoundError(copy.BUYING["lot_not_found"], context={"lot_id": str(lot_id)})
        return lot

    async def _detail(self, lot: Lot) -> LotDetail:
        [read] = await self._lot_reads([lot])
        allocations = await self._r.allocations.for_lot(lot.id)
        movements = await self._r.movements.for_lot(lot.id, limit=MOVEMENTS_SHOWN)
        return LotDetail(
            **read.model_dump(),
            allocations=[
                LotAllocationRead.model_validate(a).model_copy(
                    update={
                        "remaining_qty": a.quantity - a.issued_qty
                        if a.status == AllocationStatus.ACTIVE.value
                        else Decimal(0),
                        "unit": lot.unit,
                    }
                )
                for a in allocations
            ],
            movements=[movement_read(m) for m in movements],
        )


class PurchasingSettingsService(BuyingBase):
    """Matching tolerances, the over-receipt allowance and expiry alerts (ADR 0141 §5)."""

    async def get(self) -> PurchasingSettingsRead:
        return PurchasingSettingsRead.model_validate(await self._settings())

    async def update(
        self, data: PurchasingSettingsUpdate, *, expected_version: int | None
    ) -> PurchasingSettingsRead:
        row = await self._settings(lock=True)
        if expected_version is not None:
            ensure_version(expected_version, row.version)
        before = PurchasingSettingsRead.model_validate(row).model_dump(mode="json")
        for field, value in data.model_dump().items():
            setattr(row, field, value.value if hasattr(value, "value") else value)
        row.version += 1
        row.updated_by = self._ctx.actor_id
        await self._r.settings.flush()
        after = PurchasingSettingsRead.model_validate(row).model_dump(mode="json")
        changes = {
            k: {"from": before[k], "to": after[k]}
            for k in after
            if k != "version" and before[k] != after[k]
        }
        await self._r.audit.record(
            self._ctx,
            action=AuditAction.UPDATE,
            subject_type="purchasing_settings",
            subject_id=row.id,
            summary=copy.BUYING["settings_changed"],
            changes=changes,
        )
        await self._r.events.append(
            self._ctx,
            type="purchasing_settings.changed",
            subject_type="purchasing_settings",
            subject_id=row.id,
            payload={"fields": sorted(changes)},
        )
        return PurchasingSettingsRead.model_validate(row)


def _json(value: object) -> object:
    if isinstance(value, date):
        return value.isoformat()
    return value


# --- #301 job work (ADR 0414): the stock entry points a job work order uses. Material leaves a
# lot with an `issue_job_work` movement; processed goods and returned material come back as new
# lots with source `job_work` (no goods receipt). The order's service owns the job-work rules;
# these keep the ledger's: the lot's row lock, its unit, on hand never below what is free.


@dataclass(frozen=True)
class JobWorkIssued:
    """What left a lot for job work."""

    lot_id: uuid.UUID
    lot_ref: str
    quantity: Decimal
    unit: str
    unit_cost: Decimal | None
    cost_currency: str | None
    movement_id: uuid.UUID
    location_id: uuid.UUID | None


@dataclass(frozen=True)
class JobWorkLotIn:
    """A lot to create from a job-work receipt line."""

    product_id: uuid.UUID
    quantity: Decimal
    unit: str
    location_id: uuid.UUID
    entity_id: uuid.UUID | None
    supplier_id: uuid.UUID
    received_on: date
    reference: str
    batch_number: str | None = None
    unit_cost: Decimal | None = None
    cost_currency: str | None = None
    notes: str | None = None


class JobWorkStock(StockService):
    async def product_facts(self, ids: builtins.list[uuid.UUID]) -> dict[uuid.UUID, ProductFacts]:
        return await self._r.lookups.products(ids)

    async def unit_converters(
        self, ids: builtins.list[uuid.UUID]
    ) -> dict[uuid.UUID, UnitConverter]:
        return await self._converters(await self._r.lookups.products(ids))

    async def lot_place(self, lot_id: uuid.UUID) -> uuid.UUID | None:
        """The warehouse location a lot is in (None: in a container, or not found)."""
        lot = await self._r.lots.get_one(lot_id)
        if lot is None or lot.destination != ReceiptDestination.WAREHOUSE.value:
            return None
        return lot.location_id

    async def location_entity(self, location_id: uuid.UUID, entity_id: uuid.UUID | None) -> None:
        """422 `location_invalid` unless a live location of `entity_id` (when given)."""
        await self._live_location(location_id, entity_id=entity_id)

    async def issue_to_job_work(
        self,
        lot_id: uuid.UUID,
        *,
        product_id: uuid.UUID,
        quantity: Decimal,
        unit: str,
        occurred_on: date,
        reference: str,
        reason: str,
        entity_id: uuid.UUID | None = None,
    ) -> JobWorkIssued:
        """Take `quantity` `unit` out of the lot (its free stock) for a job worker. With
        `entity_id`, the lot must belong to that legal entity (422 `lot_entity_mismatch`): stock
        never crosses entities through a job work order."""
        lot = await self._r.lots.get_one(lot_id, lock=True)
        if lot is None:
            raise UnprocessableError(
                copy.JOB_WORK["lot_not_found"],
                details={"code": "lot_not_found", "lot_id": str(lot_id)},
            )
        if lot.product_id != product_id:
            raise UnprocessableError(
                copy.JOB_WORK["lot_product_mismatch"].format(ref=lot.ref),
                details={"code": "lot_product_mismatch", "lot": lot.ref},
            )
        if entity_id is not None and lot.entity_id != entity_id:
            raise UnprocessableError(
                copy.JOB_WORK["lot_entity_mismatch"].format(ref=lot.ref),
                details={"code": "lot_entity_mismatch", "lot": lot.ref},
            )
        self._ensure_usable(lot)
        products = await self._r.lookups.products([lot.product_id])
        converter = (await self._converters(products))[lot.product_id]
        size = self._convert(quantity, unit, lot.unit, converter)
        free = lot.on_hand_qty - lot.allocated_qty
        if size > free:
            raise UnprocessableError(
                copy.JOB_WORK["lot_insufficient"].format(
                    ref=lot.ref, available=fmt(free), unit=lot.unit
                ),
                details={
                    "code": "lot_insufficient",
                    "lot": lot.ref,
                    "available": fmt(free),
                    "unit": lot.unit,
                },
            )
        before = lot.on_hand_qty
        lot.on_hand_qty -= size
        self._touch(lot)
        await self._r.lots.flush()
        movement = await self._movement(
            lot,
            kind=MovementKind.ISSUE_JOB_WORK.value,
            quantity=-size,
            occurred_on=occurred_on,
            reason=reason[:500],
            reference=reference[:120],
        )
        await self._log(
            action=AuditAction.UPDATE,
            subject_type=LOT,
            subject_id=lot.id,
            summary=copy.BUYING["moved"].format(
                ref=lot.ref,
                kind=copy.MOVEMENT_LABELS[MovementKind.ISSUE_JOB_WORK.value].lower(),
                quantity=fmt(-size),
                unit=lot.unit,
            ),
            event="lot.issue_job_work",
            payload={
                "ref": lot.ref,
                "kind": MovementKind.ISSUE_JOB_WORK.value,
                "quantity": fmt(-size),
                "unit": lot.unit,
                "reference": reference,
            },
            changes={"on_hand_qty": {"from": fmt(before), "to": fmt(lot.on_hand_qty)}},
        )
        return JobWorkIssued(
            lot_id=lot.id,
            lot_ref=lot.ref,
            quantity=size,
            unit=lot.unit,
            unit_cost=lot.unit_cost,
            cost_currency=lot.cost_currency,
            movement_id=movement.id,
            location_id=(
                lot.location_id if lot.destination == ReceiptDestination.WAREHOUSE.value else None
            ),
        )

    async def receive_from_job_work(self, data: JobWorkLotIn) -> tuple[uuid.UUID, str]:
        """A new lot (source `job_work`) in the product's own unit with its `receipt` movement;
        returns its id and ref."""
        products = await self._r.lookups.products([data.product_id])
        product = products.get(data.product_id)
        if product is None:
            raise UnprocessableError(
                copy.BUYING["product_not_found"], details={"code": "product_not_found"}
            )
        converter = (await self._converters(products))[product.id]
        quantity = self._convert(data.quantity, data.unit, product.unit, converter)
        lot = await self._r.lots.add(
            Lot(
                tenant_id=self._ctx.tenant_id,
                entity_id=data.entity_id,
                ref=await self._numbering.next("lot", entity_id=data.entity_id),
                product_id=product.id,
                unit=product.unit,
                status=LotStatus.AVAILABLE.value,
                source=LotSource.JOB_WORK.value,
                batch_number=data.batch_number,
                supplier_id=data.supplier_id,
                destination=ReceiptDestination.WAREHOUSE.value,
                location_id=data.location_id,
                received_qty=quantity,
                on_hand_qty=quantity,
                allocated_qty=Decimal(0),
                unit_cost=data.unit_cost,
                cost_currency=data.cost_currency if data.unit_cost is not None else None,
                notes=data.notes,
                created_by=self._ctx.actor_id,
                updated_by=self._ctx.actor_id,
            )
        )
        await self._movement(
            lot,
            kind=MovementKind.RECEIPT.value,
            quantity=quantity,
            occurred_on=data.received_on,
            reason=copy.JOB_WORK["lot_reason"],
            reference=data.reference[:120],
        )
        await self._log(
            action=AuditAction.CREATE,
            subject_type=LOT,
            subject_id=lot.id,
            summary=copy.BUYING["lot_created"].format(
                ref=lot.ref, quantity=fmt(quantity), unit=lot.unit
            ),
            event="lot.created",
            payload={
                "ref": lot.ref,
                "product_id": str(lot.product_id),
                "quantity": fmt(quantity),
                "unit": lot.unit,
                "source": LotSource.JOB_WORK.value,
                "reference": data.reference,
            },
            changes={"on_hand_qty": {"from": None, "to": fmt(quantity)}},
        )
        return lot.id, lot.ref


# --- end #301

"""How many of the tenant's records use a custom master-list code (#896; ADR 0255, ADR 0074).

One `SELECT` of summed scalar subqueries. The session's tenant (forced RLS) scopes every count;
one row is one reference. Open work blocks archiving; live master data also guards edits.
"""

from __future__ import annotations

from typing import Any

from sqlalchemy import ColumnElement, Select, func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.master_list_constants import EntryKind
from app.models.orders import (
    PurchaseOrder,
    PurchaseOrderLine,
    Quotation,
    QuotationLine,
    SalesOrder,
    SalesOrderLine,
)
from app.models.price_list import PriceList, PriceListLine
from app.models.product import Product
from app.models.product_catalog import ProductPacking, ProductUnit
from app.models.shipment import Shipment, ShipmentLine
from app.models.shipment_execution import PackingList, PackingListPackage
from app.repositories.archive import (
    _LIVE_SHIPMENT,
    _OPEN_PURCHASE_ORDER,
    _OPEN_QUOTATION,
    _OPEN_SALES_ORDER,
)


def _count(from_: Any, *where: ColumnElement[bool], joins: tuple[tuple[Any, Any], ...] = ()) -> Any:
    query: Select[Any] = select(func.count()).select_from(from_)
    for target, on in joins:
        query = query.join(target, on)
    return query.where(*where).scalar_subquery()


def _open_work(kind: EntryKind, code: str) -> list[Any]:
    if kind is EntryKind.UNIT:
        return [
            _count(
                QuotationLine,
                QuotationLine.unit == code,
                Quotation.status.in_(_OPEN_QUOTATION),
                Quotation.archived_at.is_(None),
                joins=((Quotation, Quotation.id == QuotationLine.quotation_id),),
            ),
            _count(
                SalesOrderLine,
                SalesOrderLine.unit == code,
                SalesOrder.status.in_(_OPEN_SALES_ORDER),
                SalesOrder.archived_at.is_(None),
                joins=((SalesOrder, SalesOrder.id == SalesOrderLine.sales_order_id),),
            ),
            _count(
                PurchaseOrderLine,
                PurchaseOrderLine.unit == code,
                PurchaseOrder.status.in_(_OPEN_PURCHASE_ORDER),
                PurchaseOrder.archived_at.is_(None),
                joins=((PurchaseOrder, PurchaseOrder.id == PurchaseOrderLine.purchase_order_id),),
            ),
            _count(
                ShipmentLine,
                ShipmentLine.quantity_unit == code,
                *_LIVE_SHIPMENT,
                joins=((Shipment, Shipment.id == ShipmentLine.shipment_id),),
            ),
            _count(
                PackingListPackage,
                PackingListPackage.quantity_unit == code,
                *_LIVE_SHIPMENT,
                joins=(
                    (PackingList, PackingList.id == PackingListPackage.packing_list_id),
                    (Shipment, Shipment.id == PackingList.shipment_id),
                ),
            ),
        ]
    if kind is EntryKind.PACKAGE_TYPE:
        return [
            _count(
                ShipmentLine,
                ShipmentLine.package_type == code,
                *_LIVE_SHIPMENT,
                joins=((Shipment, Shipment.id == ShipmentLine.shipment_id),),
            ),
            _count(
                PackingListPackage,
                PackingListPackage.package_type == code,
                *_LIVE_SHIPMENT,
                joins=(
                    (PackingList, PackingList.id == PackingListPackage.packing_list_id),
                    (Shipment, Shipment.id == PackingList.shipment_id),
                ),
            ),
        ]
    return [
        _count(Shipment, Shipment.place_of_receipt == code, *_LIVE_SHIPMENT),
        _count(Shipment, Shipment.place_of_delivery == code, *_LIVE_SHIPMENT),
    ]


def _master_data(kind: EntryKind, code: str) -> list[Any]:
    live_product = Product.archived_at.is_(None)
    live_packing = ProductPacking.archived_at.is_(None)
    packing_join = ((Product, Product.id == ProductPacking.product_id),)
    if kind is EntryKind.UNIT:
        return [
            _count(Product, Product.unit == code, live_product),
            _count(Product, Product.weight_unit == code, live_product),
            _count(
                ProductUnit,
                ProductUnit.unit == code,
                live_product,
                joins=((Product, Product.id == ProductUnit.product_id),),
            ),
            _count(
                ProductPacking,
                ProductPacking.quantity_unit == code,
                live_packing,
                live_product,
                joins=packing_join,
            ),
            _count(
                PriceListLine,
                PriceListLine.unit == code,
                PriceList.archived_at.is_(None),
                joins=((PriceList, PriceList.id == PriceListLine.price_list_id),),
            ),
        ]
    if kind is EntryKind.PACKAGE_TYPE:
        return [
            _count(
                ProductPacking,
                ProductPacking.package_type == code,
                live_packing,
                live_product,
                joins=packing_join,
            ),
            _count(
                ProductPacking,
                ProductPacking.inner_package_type == code,
                live_packing,
                live_product,
                joins=packing_join,
            ),
        ]
    return []


class MasterListUsageRepository:
    def __init__(self, db: AsyncSession) -> None:
        self._db = db

    async def count(self, kind: EntryKind, code: str, *, include_master_data: bool) -> int:
        """References to `code` in the session tenant's records (rules: issue #896 §2)."""
        parts = _open_work(kind, code)
        if include_master_data:
            parts += _master_data(kind, code)
        if not parts:
            return 0
        total = parts[0]
        for part in parts[1:]:
            total = total + part
        return int((await self._db.execute(select(total))).scalar_one())

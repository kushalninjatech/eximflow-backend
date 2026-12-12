"""Create a shipment from a confirmed sales order (orders -> shipments glue, ADR 0041).

The customer, Incoterm and named place, payment method and currency come from the order; the
lane (destination, ports, mode) from the request, the destination defaulting to the customer's
country. Order lines become cargo lines (quantity and unit, HS code from the product, value =
the printed line total in the order currency, ADR 0023). Everything is written through
`ShipmentCoordinator`, so required documents are computed as for any shipment.
"""

from __future__ import annotations

import uuid

from pydantic import ValidationError

from app.core import copy
from app.core.exceptions import NotFoundError, UnprocessableError
from app.core.order_constants import SalesOrderStatus
from app.core.tenancy import TenantContext
from app.repositories.shipment import ShipmentRepositories
from app.schemas.shipment import ShipmentCreate, ShipmentLineCreate, ShipmentRead
from app.schemas.shipment_requirement import ShipmentFromOrder
from app.services.order_support import OrderRepositories
from app.services.shipments.coordinator import ShipmentCoordinator
from app.services.shipments.proposals import LineAdded

SHIPPABLE = frozenset({SalesOrderStatus.CONFIRMED.value, SalesOrderStatus.PARTIALLY_SHIPPED.value})


def _first_error(exc: ValidationError) -> str:
    errors = exc.errors()
    return str(errors[0].get("msg", "Not valid.")).removeprefix("Value error, ")


class ShipmentFromOrderService:
    def __init__(
        self,
        ctx: TenantContext,
        orders: OrderRepositories,
        shipments: ShipmentRepositories,
        coordinator: ShipmentCoordinator,
    ) -> None:
        self._ctx = ctx
        self._orders = orders
        self._shipments = shipments
        self._coordinator = coordinator

    async def create(self, sales_order_id: uuid.UUID, data: ShipmentFromOrder) -> ShipmentRead:
        order = await self._orders.sales_orders.get(sales_order_id)
        if order is None:
            raise NotFoundError(copy.SHIPMENT["sales_order_not_found"])
        if order.status not in SHIPPABLE:
            raise UnprocessableError(
                copy.SHIPMENT["from_order_status"],
                details={"code": "sales_order_not_confirmed", "status": order.status},
            )
        if order.payment_method is None:
            raise UnprocessableError(
                copy.SHIPMENT["from_order_payment"], details={"code": "payment_method_missing"}
            )
        if order.incoterm is None:
            raise UnprocessableError(
                copy.SHIPMENT["from_order_incoterm"], details={"code": "incoterm_missing"}
            )
        customer = await self._shipments.parties.get_live(order.customer_id)
        destination = data.destination_country or (customer.country if customer else None)
        try:
            create = ShipmentCreate(
                trade_direction=order.trade_direction,
                # --- #38 trade flow (ADR 0301): the order's flow; the coordinator checks the
                # countries for it (422 trade_flow_countries).
                trade_flow=order.trade_flow,
                # --- end #38
                customer_id=order.customer_id,
                mode=data.mode,
                origin_country=data.origin_country,
                destination_country=destination,
                pol=data.pol,
                pod=data.pod,
                incoterm=order.incoterm,
                incoterm_place=order.incoterm_place,
                payment_method=order.payment_method,
                sales_order_id=order.id,
                packing_material=data.packing_material,
                owner_user_id=data.owner_user_id,
                etd=data.etd,
                eta=data.eta,
            )
        except ValidationError as exc:
            raise UnprocessableError(
                _first_error(exc), details={"code": "shipment_invalid"}
            ) from exc
        shipment = await self._coordinator.create(create)
        if not data.copy_lines:
            return shipment
        for line in await self._orders.sales_order_lines.for_parent(order.id):
            product = await self._shipments.products.get_live(line.product_id)
            hs_code = product.hs_code if product is not None else None
            try:
                cargo = ShipmentLineCreate(
                    product_id=line.product_id,
                    sales_order_line_id=line.id,
                    description=line.description,
                    hs_code=hs_code,
                    quantity=line.quantity,
                    quantity_unit=line.unit,
                    value_amount=line.line_total,
                    value_currency=order.currency if line.line_total is not None else None,
                    tax_rate_pct=line.tax_rate_pct,  # --- #640 line tax rate
                )
            except ValidationError as exc:
                raise UnprocessableError(
                    _first_error(exc), details={"code": "line_invalid", "line_no": line.line_no}
                ) from exc
            shipment = (await self._coordinator.apply(shipment.id, LineAdded(line=cargo))).shipment
        return shipment

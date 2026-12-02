"""`open_orders`: a row is an order line; rows with the same order number are one sales order
(ADR 0112, 0114 §1).

Created through `SalesOrderService.open_balance`: the order as on create, keeping its number and
PI, each line's quantity shipped before the import, then confirmed (partially shipped when
something shipped). An order number that exists is a duplicate.
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from datetime import date
from decimal import Decimal

from pydantic import ValidationError

from app.core.constants import PartyRole
from app.core.exceptions import UnprocessableError
from app.core.integration_constants import ImportedSubject, ImportField, ImportKind
from app.core.numbering import DEFAULT_SERIES
from app.core.order_constants import IncotermCode, PaymentMethod
from app.schemas.orders import SalesOrderCreate, SalesOrderLineIn, SalesOrderOpening
from app.services.imports.importers import RecordMarker
from app.services.imports.kinds import spec_for
from app.services.imports.links import PartyDirectory
from app.services.imports.opening.context import OpeningContext, SalesOrders
from app.services.imports.opening.grouped import GroupedImporter, Lines
from app.services.imports.opening.loading import line_unit, load_parties, load_products
from app.services.imports.opening.reader import RowReader
from app.services.imports.opening.refs import (
    Numbering,
    OrderDirectory,
    ProductDirectory,
    ProductRef,
    WorkspaceFacts,
    resolve_buyer,
)
from app.services.imports.values import RowError, row_error

F = ImportField

PAYMENT_METHODS: dict[str, PaymentMethod] = {
    "advance": PaymentMethod.ADVANCE, "advance payment": PaymentMethod.ADVANCE,
    "prepayment": PaymentMethod.ADVANCE, "cia": PaymentMethod.ADVANCE,
    "lc": PaymentMethod.LC_SIGHT, "lc sight": PaymentMethod.LC_SIGHT,
    "lc at sight": PaymentMethod.LC_SIGHT, "sight lc": PaymentMethod.LC_SIGHT,
    "lc usance": PaymentMethod.LC_USANCE, "usance lc": PaymentMethod.LC_USANCE,
    "cad": PaymentMethod.CAD, "cash against documents": PaymentMethod.CAD,
    "dp": PaymentMethod.DP, "d p": PaymentMethod.DP,
    "documents against payment": PaymentMethod.DP,
    "da": PaymentMethod.DA, "d a": PaymentMethod.DA,
    "documents against acceptance": PaymentMethod.DA,
    "open account": PaymentMethod.OPEN_ACCOUNT, "oa": PaymentMethod.OPEN_ACCOUNT,
    "mixed": PaymentMethod.MIXED,
}  # fmt: skip
PAYMENT_CHOICES = "advance, LC at sight, LC usance, CAD, DP, DA, open account or mixed."
DEFAULTS = {key: (template, reset.value) for key, (template, reset) in DEFAULT_SERIES.items()}


@dataclass(frozen=True)
class OrderHeader:
    number: str
    customer_id: uuid.UUID
    customer_po_number: str | None
    customer_po_date: date | None
    pi_number: str | None
    pi_date: date | None
    currency: str
    incoterm: IncotermCode
    incoterm_place: str | None
    payment_term_id: uuid.UUID | None
    payment_terms: str | None
    payment_method: PaymentMethod | None
    latest_ship_date: date | None
    notes: str | None


@dataclass(frozen=True)
class OrderLine:
    product: ProductRef
    description: str
    quantity: Decimal
    unit: str
    unit_price: Decimal
    shipped: Decimal


def schema_error(exc: ValidationError) -> UnprocessableError:
    """A schema the row checks let through but the module refuses: the row can't be created."""
    first = exc.errors()[0]
    where = ".".join(str(p) for p in first.get("loc", ()))
    return UnprocessableError(f"{where}: {first.get('msg', 'invalid')}".strip(": "))


class OpenOrderImporter(GroupedImporter[OrderHeader, OrderLine]):
    duplicate_code = "order_number"

    def __init__(self, ctx: OpeningContext, orders: SalesOrders, marker: RecordMarker) -> None:
        super().__init__(spec_for(ImportKind.OPEN_ORDERS), marker)
        self._ctx = ctx
        self._target = orders
        self._products = ProductDirectory(())
        self._parties = PartyDirectory(())
        self._orders = OrderDirectory((), ())
        self._terms: dict[str, uuid.UUID] = {}
        self._numbering = Numbering()
        self._workspace: WorkspaceFacts | None = None

    async def load(self) -> None:
        self._products = await load_products(self._ctx)
        self._parties = await load_parties(self._ctx)
        self._orders = OrderDirectory(
            await self._ctx.lookup.orders(), await self._ctx.lookup.order_lines()
        )
        self._terms = {
            name.casefold().strip(): term_id
            for term_id, name in await self._ctx.lookup.payment_terms()
        }
        self._numbering = Numbering.of(await self._ctx.lookup.series(), DEFAULTS)
        self._workspace = await self._ctx.workspace()

    def check_header(self, reader: RowReader) -> OrderHeader | None:
        assert self._workspace is not None
        number = reader.text(F.ORDER_NUMBER, required=True, max_len=64)
        if number is not None and self._orders.taken(number) is None:
            self._numbering.check(reader, F.ORDER_NUMBER, number, ["sales_order"], self._workspace)
        buyer = resolve_buyer(self._parties, reader, what="order", role=PartyRole.CUSTOMER.value)
        po_number = reader.text(F.CUSTOMER_PO_NUMBER, max_len=100)
        po_date = reader.date(F.CUSTOMER_PO_DATE)
        pi_number = reader.text(F.PI_NUMBER, max_len=64)
        if pi_number is not None:
            if self._orders.pi_taken(pi_number):
                reader.fail(F.PI_NUMBER, "number_taken", value=pi_number)
            else:
                self._numbering.check(reader, F.PI_NUMBER, pi_number, ["proforma"], self._workspace)
        pi_date = reader.date(F.PI_DATE)
        currency = reader.currency(F.CURRENCY, required=True)
        incoterm = reader.incoterm(F.INCOTERM, required=True)
        place = reader.text(F.INCOTERM_PLACE, max_len=200)
        term_id: uuid.UUID | None = None
        wording: str | None = None
        term = reader.text(F.PAYMENT_TERM, max_len=500)
        if term is not None:
            term_id = self._terms.get(term.casefold())
            wording = None if term_id is not None else term
        method = reader.choice(F.PAYMENT_METHOD, PAYMENT_METHODS, choices=PAYMENT_CHOICES)
        latest = reader.date(F.LATEST_SHIP_DATE)
        notes = reader.text(F.NOTES, max_len=5000)
        if reader.errors or None in (number, buyer, currency, incoterm):
            return None
        assert number is not None
        assert buyer is not None
        assert currency is not None
        assert incoterm is not None
        return OrderHeader(
            number=number,
            customer_id=buyer.party_id,
            customer_po_number=po_number,
            customer_po_date=po_date,
            pi_number=pi_number,
            pi_date=pi_date,
            currency=currency,
            incoterm=incoterm,
            incoterm_place=place,
            payment_term_id=term_id,
            payment_terms=wording,
            payment_method=method,
            latest_ship_date=latest,
            notes=notes,
        )

    def check_line(self, reader: RowReader, header: OrderHeader | None) -> OrderLine | None:
        sku = reader.text(F.SKU, required=True, max_len=64)
        product: ProductRef | None = None
        if sku is not None:
            found = self._products.resolve(sku)
            if isinstance(found, RowError):
                reader.errors.append(found)
            else:
                product = found
        unit = line_unit(reader, product) if product is not None else None
        quantity = reader.quantity(F.QUANTITY, required=True)
        price = reader.price(F.UNIT_PRICE, required=True)
        shipped = reader.zero_or_quantity(F.SHIPPED_QUANTITY)
        if quantity is not None and shipped > quantity:
            reader.fail(F.SHIPPED_QUANTITY, "shipped_above_ordered")
        description = reader.text(F.DESCRIPTION, max_len=1000)
        if product is None or unit is None or quantity is None or price is None or reader.errors:
            return None
        return OrderLine(
            product=product,
            description=description or product.name,
            quantity=quantity,
            unit=unit,
            unit_price=price,
            shipped=shipped,
        )

    def check_group(
        self, header: OrderHeader, lines: Lines[OrderLine]
    ) -> dict[int, list[RowError]]:
        if lines and all(line.shipped >= line.quantity for _, line in lines):
            return {lines[0][0]: [row_error(F.SHIPPED_QUANTITY, "nothing_open")]}
        return {}

    def existing(self, value: str) -> tuple[uuid.UUID, str] | None:
        found = self._orders.taken(value)
        return (found.id, found.ref) if found is not None else None

    async def create(
        self, header: OrderHeader, lines: Lines[OrderLine]
    ) -> tuple[ImportedSubject, uuid.UUID]:
        try:
            data = SalesOrderOpening(
                order=SalesOrderCreate(
                    customer_id=header.customer_id,
                    currency=header.currency,
                    incoterm=header.incoterm,
                    incoterm_place=header.incoterm_place,
                    payment_terms=header.payment_terms,
                    payment_term_id=header.payment_term_id,
                    customer_po_number=header.customer_po_number,
                    customer_po_date=header.customer_po_date,
                    payment_method=header.payment_method,
                    latest_ship_date=header.latest_ship_date,
                    notes=header.notes,
                    lines=[
                        SalesOrderLineIn(
                            product_id=line.product.id,
                            description=line.description,
                            quantity=line.quantity,
                            unit=line.unit,
                            unit_price=line.unit_price,
                        )
                        for _, line in lines
                    ],
                ),
                ref=header.number,
                pi_number=header.pi_number,
                pi_date=header.pi_date,
                shipped=[line.shipped for _, line in lines],
            )
        except ValidationError as exc:
            raise schema_error(exc) from exc
        order = await self._target.open_balance(data)
        return ImportedSubject.SALES_ORDER, order.id

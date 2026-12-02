"""`open_invoices`: one row per invoice issued before the workspace started (ADR 0112, 0114 §2).

Created through `ReceivablesService.open_balance` with its own number, dates, total and what is
still outstanding; an optional exchange rate becomes an FX rate (invoice currency → base) through
`PaymentService.create_rate`, never overwriting a different rate already recorded for that day.
An invoice number that exists (or an earlier row of the file) is a duplicate.
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass, field
from datetime import date
from decimal import Decimal

from app.core.integration_constants import ImportedSubject, ImportField, ImportKind
from app.core.numbering import DEFAULT_SERIES
from app.core.order_constants import SalesOrderStatus
from app.core.payment_constants import FxRateSource
from app.schemas.payments import FxRateCreate, InvoiceOpening
from app.services.imports.importers import RecordMarker, Values, _Importer
from app.services.imports.kinds import spec_for
from app.services.imports.links import PartyDirectory
from app.services.imports.opening.context import FxRates, Invoices, OpeningContext
from app.services.imports.opening.loading import load_parties
from app.services.imports.opening.reader import RowReader
from app.services.imports.opening.refs import (
    InvoiceDirectory,
    Numbering,
    OrderDirectory,
    ShipmentDirectory,
    WorkspaceFacts,
    number_key,
    resolve_buyer,
)
from app.services.imports.values import RowError, row_error, validated

F = ImportField
DEFAULTS = {key: (template, reset.value) for key, (template, reset) in DEFAULT_SERIES.items()}
INVOICEABLE = frozenset(
    {
        SalesOrderStatus.CONFIRMED,
        SalesOrderStatus.PARTIALLY_SHIPPED,
        SalesOrderStatus.SHIPPED,
        SalesOrderStatus.CLOSED,
    }
)
RATE_PLACES = 8


@dataclass(frozen=True, slots=True)
class NumberKey:
    """A record known by its number: an existing one (id) or an earlier row of the file."""

    id: uuid.UUID | None
    number: str
    row: int | None = None

    @property
    def label(self) -> str:
        return self.number


@dataclass
class InvoiceRow:
    invoice: InvoiceOpening | None = None
    rate: tuple[date, Decimal] | None = None
    errors: list[RowError] = field(default_factory=list)


class OpenInvoiceImporter(_Importer[InvoiceRow, NumberKey]):
    def __init__(
        self, ctx: OpeningContext, invoices: Invoices, rates: FxRates, marker: RecordMarker
    ) -> None:
        super().__init__(spec_for(ImportKind.OPEN_INVOICES))
        self._ctx = ctx
        self._target = invoices
        self._rates_target = rates
        self._marker = marker
        self._parties = PartyDirectory(())
        self._orders = OrderDirectory((), ())
        self._shipments = ShipmentDirectory(())
        self._invoices = InvoiceDirectory(())
        self._numbering = Numbering()
        self._rates: dict[tuple[str, date], Decimal] = {}
        self._workspace: WorkspaceFacts | None = None

    async def load(self) -> None:
        self._workspace = await self._ctx.workspace()
        self._parties = await load_parties(self._ctx)
        self._orders = OrderDirectory(
            await self._ctx.lookup.orders(), await self._ctx.lookup.order_lines()
        )
        self._shipments = ShipmentDirectory(await self._ctx.lookup.shipments())
        invoices = await self._ctx.lookup.invoices()
        self._invoices = InvoiceDirectory(invoices)
        self._numbering = Numbering.of(await self._ctx.lookup.series(), DEFAULTS)
        self._rates = await self._ctx.lookup.manual_rates(self._workspace.base_currency)
        self._keys = [NumberKey(i.id, i.ref) for i in invoices]

    def check(self, values: Values) -> InvoiceRow:
        ws = self._workspace
        assert ws is not None
        reader = RowReader(values)
        out = InvoiceRow(errors=reader.errors)
        number = reader.text(F.INVOICE_NUMBER, required=True, max_len=64)
        if number is not None and self._invoices.taken(number) is None:
            self._numbering.check(reader, F.INVOICE_NUMBER, number, ["invoice"], ws)
        buyer = resolve_buyer(self._parties, reader, what="invoice")
        currency = reader.currency(F.CURRENCY, required=True)
        order_id = self._order(reader, buyer.party_id if buyer else None, currency)
        shipment_id = self._shipment(reader, buyer.party_id if buyer else None, order_id)
        issued = reader.date(F.INVOICE_DATE, required=True)
        due = reader.date(F.DUE_DATE)
        if issued and due and due < issued:
            reader.fail(F.DUE_DATE, "date_order", other=f"the invoice date ({issued:%d/%m/%Y})")
        terms = reader.whole(F.PAYMENT_TERMS_DAYS, 0, 720)
        total = reader.amount(F.INVOICE_AMOUNT, currency, required=True)
        outstanding = reader.amount(F.OUTSTANDING_AMOUNT, currency, required=True, allow_zero=True)
        if total is not None and outstanding is not None and outstanding > total:
            reader.fail(F.OUTSTANDING_AMOUNT, "outstanding_above_total")
        reference = reader.text(F.CUSTOMER_PO_NUMBER, max_len=100)
        notes = reader.text(F.NOTES, max_len=5000)
        out.rate = self._rate(reader, currency, ws)
        if reader.errors or None in (number, buyer, currency, issued, total, outstanding):
            return out
        assert buyer is not None
        out.invoice = validated(
            InvoiceOpening,
            {
                "ref": number,
                "customer_id": buyer.party_id,
                "currency": currency,
                "issue_date": issued,
                "due_date": due,
                "payment_terms_days": None if due is not None else terms,
                "total_amount": total,
                "outstanding_amount": outstanding,
                "sales_order_id": order_id,
                "shipment_id": shipment_id,
                "buyer_reference": reference,
                "notes": notes,
            },
            reader.errors,
            {"due_date": F.DUE_DATE, "payment_terms_days": F.PAYMENT_TERMS_DAYS},
            F.INVOICE_NUMBER,
        )
        return out

    def _order(
        self, reader: RowReader, customer_id: uuid.UUID | None, currency: str | None
    ) -> uuid.UUID | None:
        if not reader.has(F.ORDER_NUMBER):
            return None
        found = self._orders.resolve(reader.values[F.ORDER_NUMBER], F.ORDER_NUMBER)
        if isinstance(found, RowError):
            reader.errors.append(found)
            return None
        if customer_id is not None and found.customer_id != customer_id:
            reader.fail(F.ORDER_NUMBER, "order_other_buyer", order=found.ref)
        elif currency is not None and found.currency != currency:
            reader.fail(F.CURRENCY, "order_currency", order=found.ref, currency=found.currency)
        elif found.status not in INVOICEABLE:
            reader.fail(F.ORDER_NUMBER, "order_not_invoiceable", order=found.ref)
        else:
            return found.id
        return None

    def _shipment(
        self, reader: RowReader, customer_id: uuid.UUID | None, order_id: uuid.UUID | None
    ) -> uuid.UUID | None:
        if not reader.has(F.SHIPMENT_NUMBER):
            return None
        found = self._shipments.resolve(reader.values[F.SHIPMENT_NUMBER], F.SHIPMENT_NUMBER)
        if isinstance(found, RowError):
            reader.errors.append(found)
            return None
        if customer_id is not None and found.customer_id != customer_id:
            reader.fail(F.SHIPMENT_NUMBER, "shipment_other_buyer", shipment=found.ref)
            return None
        if order_id is not None and found.sales_order_id not in (None, order_id):
            reader.fail(F.SHIPMENT_NUMBER, "shipment_other_order", shipment=found.ref)
            return None
        return found.id

    def _rate(
        self, reader: RowReader, currency: str | None, ws: WorkspaceFacts
    ) -> tuple[date, Decimal] | None:
        if not reader.has(F.FX_RATE):
            return None
        rate = reader.amount(F.FX_RATE, None)
        on = reader.date(F.FX_RATE_DATE) or ws.today
        if rate is None or currency is None:
            return None
        if currency == ws.base_currency:
            reader.fail(F.FX_RATE, "fx_same_currency")
            return None
        if rate.as_tuple().exponent < -RATE_PLACES:  # type: ignore[operator]
            reader.fail(F.FX_RATE, "out_of_range", low=0, high="8 decimals")
            return None
        known = self._rates.get((currency, on))
        if known is not None and known != rate:
            reader.fail(
                F.FX_RATE,
                "fx_rate_conflict",
                rate=format(known.normalize(), "f"),
                pair=f"{currency}/{ws.base_currency}",
                date=f"{on:%d/%m/%Y}",
            )
            return None
        return on, rate

    def errors(self, row: InvoiceRow) -> list[RowError]:
        if row.errors or row.invoice is not None:
            return row.errors
        return [row_error(None, "row_invalid")]

    def key(
        self, row: InvoiceRow, *, entity_id: uuid.UUID | None, row_number: int | None
    ) -> NumberKey:
        assert row.invoice is not None
        return NumberKey(entity_id, row.invoice.ref, row=row_number)

    def accepted(self, row: InvoiceRow) -> None:
        # Later rows of the file see this row's rate.
        if row.rate is not None and row.invoice is not None:
            on, rate = row.rate
            self._rates.setdefault((row.invoice.currency, on), rate)

    def find(self, key: NumberKey) -> tuple[NumberKey, str] | None:
        wanted = number_key(key.number)
        for other in self._keys:
            if number_key(other.number) == wanted:
                return other, "invoice_number"
        return None

    async def create(self, row: InvoiceRow) -> uuid.UUID:
        assert row.invoice is not None
        ws = self._workspace
        assert ws is not None
        if row.rate is not None:
            on, rate = row.rate
            await self._rates_target.create_rate(
                FxRateCreate(
                    base=row.invoice.currency,
                    quote=ws.base_currency,
                    rate_date=on,
                    rate=rate,
                    source=FxRateSource.MANUAL,
                )
            )
        return (await self._target.open_balance(row.invoice)).id

    async def created(self, row: InvoiceRow, entity_id: uuid.UUID, row_number: int) -> None:
        await self._marker.mark(ImportedSubject.INVOICE, entity_id, [row_number])

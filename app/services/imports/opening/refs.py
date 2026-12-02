"""What open-balance rows link to, resolved exactly (ADR 0112 §3): products by SKU, sales orders
by number (or PI number), shipments and invoices by number, buyers by tax ID or name (ADR 0107's
rules), numbering series by key. Numbers compare case-insensitively with spacing ignored; there
is no fuzzy match, so a wrong link never happens silently."""

from __future__ import annotations

import uuid
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from datetime import date
from decimal import Decimal

from app.core.constants import NumberingReset
from app.core.integration_constants import ImportField
from app.core.numbering import SeriesState, could_issue, period_label, render
from app.repositories.imports import (
    InvoiceFact,
    OrderFact,
    OrderLineFact,
    SeriesFact,
    ShipmentFact,
)
from app.services.imports.links import PartyDirectory
from app.services.imports.opening.reader import RowReader
from app.services.imports.values import PartyLink, RowError, row_error
from app.services.product_units import UnitConverter, UnitFacts

F = ImportField


def number_key(value: str) -> str:
    """How record numbers compare: case and spacing ignored."""
    return "".join(value.split()).casefold()


@dataclass(frozen=True)
class WorkspaceFacts:
    """The workspace an import runs in: its day (in its time zone), base currency, home country
    (its country pack) and fiscal-year start (for numbering periods)."""

    today: date
    base_currency: str
    country: str | None
    fiscal_year_start_month: int


# ---------------------------------------------------------------- products


@dataclass(frozen=True)
class ProductRef:
    id: uuid.UUID
    sku: str
    name: str
    unit: str
    archived: bool
    converter: UnitConverter


class ProductDirectory:
    def __init__(self, products: Iterable[ProductRef]) -> None:
        self._by_sku = {number_key(p.sku): p for p in products}

    def resolve(self, sku: str) -> ProductRef | RowError:
        product = self._by_sku.get(number_key(sku.replace(" ", "-"))) or self._by_sku.get(
            number_key(sku)
        )
        if product is None:
            return row_error(F.SKU, "product_not_found", value=sku.strip())
        if product.archived:
            return row_error(F.SKU, "product_archived", value=product.sku)
        return product


def converters(
    units: Iterable[tuple[str, str, Decimal | None]],
    product_units: Iterable[tuple[uuid.UUID, str, Decimal]],
) -> tuple[Mapping[str, UnitFacts], Mapping[uuid.UUID, dict[str, Decimal]]]:
    facts = {code: UnitFacts(code, kind, factor) for code, kind, factor in units}
    typed: dict[uuid.UUID, dict[str, Decimal]] = {}
    for product_id, unit, factor in product_units:
        typed.setdefault(product_id, {})[unit] = factor
    return facts, typed


# ---------------------------------------------------------------- orders, shipments, invoices


@dataclass(frozen=True)
class OrderRef:
    id: uuid.UUID
    ref: str
    pi_number: str | None
    customer_id: uuid.UUID
    currency: str
    status: str
    archived: bool
    lines: tuple[OrderLineFact, ...] = ()


class OrderDirectory:
    def __init__(self, orders: Iterable[OrderFact], lines: Iterable[OrderLineFact]) -> None:
        by_order: dict[uuid.UUID, list[OrderLineFact]] = {}
        for line in lines:
            by_order.setdefault(line.sales_order_id, []).append(line)
        self._by_ref: dict[str, OrderRef] = {}
        self._by_pi: dict[str, list[OrderRef]] = {}
        for o in orders:
            ref = OrderRef(
                o.id,
                o.ref,
                o.pi_number,
                o.customer_id,
                o.currency,
                o.status,
                o.archived,
                tuple(by_order.get(o.id, ())),
            )
            self._by_ref[number_key(o.ref)] = ref
            if o.pi_number:
                self._by_pi.setdefault(number_key(o.pi_number), []).append(ref)

    def taken(self, number: str) -> OrderRef | None:
        """The order already numbered so (archived ones too: numbers are unique)."""
        return self._by_ref.get(number_key(number))

    def pi_taken(self, number: str) -> bool:
        return number_key(number) in self._by_pi

    def resolve(self, number: str, target: ImportField) -> OrderRef | RowError:
        """The live order a row names by its number, else by its PI number."""
        found = self._by_ref.get(number_key(number))
        if found is None:
            by_pi = self._by_pi.get(number_key(number), [])
            found = by_pi[0] if len(by_pi) == 1 else None
        if found is None or found.archived:
            return row_error(target, "order_not_found", value=number.strip())
        return found


class ShipmentDirectory:
    def __init__(self, shipments: Iterable[ShipmentFact]) -> None:
        self._by_ref = {number_key(s.ref): s for s in shipments}

    def taken(self, number: str) -> ShipmentFact | None:
        return self._by_ref.get(number_key(number))

    def resolve(self, number: str, target: ImportField) -> ShipmentFact | RowError:
        found = self._by_ref.get(number_key(number))
        if found is None:
            return row_error(target, "shipment_not_found", value=number.strip())
        return found


class InvoiceDirectory:
    def __init__(self, invoices: Iterable[InvoiceFact]) -> None:
        self._by_ref = {number_key(i.ref): i for i in invoices}

    def taken(self, number: str) -> InvoiceFact | None:
        return self._by_ref.get(number_key(number))

    def resolve(self, number: str, target: ImportField) -> InvoiceFact | RowError:
        found = self._by_ref.get(number_key(number))
        if found is None:
            return row_error(target, "invoice_not_found", value=number.strip())
        return found


# ---------------------------------------------------------------- buyers


def resolve_buyer(
    parties: PartyDirectory, reader: RowReader, *, what: str, role: str | None = None
) -> PartyLink | None:
    """The buyer a row names by tax ID or name (ADR 0107 §2 rules), errors on the buyer's
    fields; with `role`, the party must have it (a sales order's customer)."""
    name = reader.values.get(F.BUYER, "").strip() or None
    tax_id = reader.values.get(F.BUYER_TAX_ID, "").strip() or None
    if name is None and tax_id is None:
        reader.fail(F.BUYER, "required")
        return None
    found = parties.resolve(
        name=name,
        tax_id=tax_id,
        country=None,
        name_field=F.BUYER,
        tax_field=F.BUYER_TAX_ID,
        archived_code="buyer_archived",
        what=what,
    )
    if isinstance(found, RowError):
        reader.errors.append(found)
        return None
    if role is not None and role not in parties.roles(found.party_id):
        reader.fail(
            F.BUYER_TAX_ID if tax_id else F.BUYER, "buyer_role", value=found.label, role=role
        )
        return None
    return found


# ---------------------------------------------------------------- numbering


@dataclass(frozen=True)
class Numbering:
    """The workspace's series, to refuse a kept number a series could still issue (ADR 0112
    §4). A series nobody has used yet is its default."""

    series: Mapping[str, SeriesState] = field(default_factory=dict)

    @classmethod
    def of(cls, facts: Sequence[SeriesFact], defaults: Mapping[str, tuple[str, str]]) -> Numbering:
        out = {
            key: SeriesState(template, NumberingReset(reset), 1, None)
            for key, (template, reset) in defaults.items()
        }
        for f in facts:
            out[f.key] = SeriesState(
                f.template, NumberingReset(f.reset), f.next_value, f.period_label
            )
        return cls(out)

    def check(
        self,
        reader: RowReader,
        target: ImportField,
        number: str,
        keys: Sequence[str],
        workspace: WorkspaceFacts,
    ) -> None:
        for key in keys:
            series = self.series.get(key)
            if series is None:
                continue
            if could_issue(
                series,
                number,
                today=workspace.today,
                fiscal_year_start_month=workspace.fiscal_year_start_month,
            ):
                current = period_label(
                    series.reset, workspace.today, workspace.fiscal_year_start_month
                )
                next_value = series.next_value if series.period_label == current else 1
                preview = render(
                    series.template, next_value, workspace.today, workspace.fiscal_year_start_month
                )
                reader.fail(
                    target,
                    "number_in_series",
                    value=number,
                    series=key.replace("_", " "),
                    next_number=preview,
                )
                return

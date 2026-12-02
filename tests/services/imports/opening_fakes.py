"""A synthetic workspace for the open-balance importers (ADR 0112): what rows link to, and target
services that record what they were asked to create. The template examples resolve in it."""

from __future__ import annotations

import csv
import uuid
from collections.abc import Sequence
from dataclasses import dataclass, field
from datetime import date
from decimal import Decimal
from pathlib import Path
from types import SimpleNamespace
from typing import Any

from app.core.integration_constants import ImportedSubject, ImportField, ImportKind
from app.models.party import Party
from app.repositories.imports import (
    InvoiceFact,
    OrderFact,
    OrderLineFact,
    ProductFact,
    RealisationFact,
    SeriesFact,
    ShipmentFact,
)
from app.schemas.letter_of_credit import LCCreate
from app.schemas.orders import SalesOrderOpening
from app.schemas.payments import FxRateCreate, InvoiceOpening, RealisationOpening
from app.schemas.price_list import PriceListCreate, PriceListLinesWrite, PriceListUpdate
from app.schemas.shipment import ShipmentCreate
from app.services.imports.importers import Decision, RowInput, Values
from app.services.imports.kinds import (
    EXAMPLE_COMPANY,
    EXAMPLE_INVOICE,
    EXAMPLE_ORDER,
    EXAMPLE_SHIPMENT,
    EXAMPLE_SKU,
    spec_for,
)
from app.services.imports.opening.kit import OpeningKit
from app.services.imports.opening.refs import WorkspaceFacts

UNITS_CSV = Path(__file__).resolve().parents[3] / "app" / "seed" / "reference" / "units.csv"
TODAY = date(2026, 12, 2)

BUYER_ID = uuid.UUID("00000000-0000-7000-8000-000000000001")
OTHER_BUYER_ID = uuid.UUID("00000000-0000-7000-8000-000000000002")
SUPPLIER_ID = uuid.UUID("00000000-0000-7000-8000-000000000003")
ARCHIVED_ID = uuid.UUID("00000000-0000-7000-8000-000000000004")
PRODUCT_ID = uuid.UUID("00000000-0000-7000-8000-000000000010")
PIECES_ID = uuid.UUID("00000000-0000-7000-8000-000000000011")
OLD_PRODUCT_ID = uuid.UUID("00000000-0000-7000-8000-000000000012")
ORDER_ID = uuid.UUID("00000000-0000-7000-8000-000000000020")
ORDER_LINE_ID = uuid.UUID("00000000-0000-7000-8000-000000000021")
DRAFT_ORDER_ID = uuid.UUID("00000000-0000-7000-8000-000000000022")
SHIPMENT_ID = uuid.UUID("00000000-0000-7000-8000-000000000030")
INVOICE_ID = uuid.UUID("00000000-0000-7000-8000-000000000040")
UNPAID_INVOICE_ID = uuid.UUID("00000000-0000-7000-8000-000000000041")
LC_ID = uuid.UUID("00000000-0000-7000-8000-000000000050")
LIST_ID = uuid.UUID("00000000-0000-7000-8000-000000000060")
TERM_ID = uuid.UUID("00000000-0000-7000-8000-000000000070")


def party(
    party_id: uuid.UUID,
    name: str,
    country: str,
    *,
    roles: Sequence[str] = ("customer",),
    tax: str | None = None,
    archived: bool = False,
) -> Party:
    return Party(
        id=party_id,
        legal_name=name,
        display_name=None,
        country=country,
        roles=list(roles),
        tax_ids=[{"type": "VAT", "value": tax}] if tax else [],
        email_domains=[],
        archived_at=TODAY if archived else None,
    )


def unit_rows() -> list[tuple[str, str, Decimal | None]]:
    with UNITS_CSV.open(encoding="utf-8") as fh:
        return [
            (r["code"], r["kind"], Decimal(r["factor_to_base"]) if r["factor_to_base"] else None)
            for r in csv.DictReader(fh)
        ]


@dataclass
class FakeLookup:
    """`OpeningLookup` over in-memory facts (the template's examples exist)."""

    products_: list[ProductFact] = field(
        default_factory=lambda: [
            ProductFact(PRODUCT_ID, EXAMPLE_SKU, "Example cumin seeds", "KGM", False),
            ProductFact(PIECES_ID, "VALVE-1", "Ball valve", "H87", False),
            ProductFact(OLD_PRODUCT_ID, "OLD-1", "Old product", "KGM", True),
        ]
    )
    orders_: list[OrderFact] = field(
        default_factory=lambda: [
            OrderFact(
                ORDER_ID, EXAMPLE_ORDER, "PI/26-27/001", BUYER_ID, "USD", "partially_shipped", False
            ),
            OrderFact(DRAFT_ORDER_ID, "SO-DRAFT-1", None, BUYER_ID, "USD", "draft", False),
        ]
    )
    order_lines_: list[OrderLineFact] = field(
        default_factory=lambda: [
            OrderLineFact(ORDER_LINE_ID, ORDER_ID, PRODUCT_ID, "KGM", Decimal(10000)),
        ]
    )
    shipments_: list[ShipmentFact] = field(
        default_factory=lambda: [
            ShipmentFact(SHIPMENT_ID, EXAMPLE_SHIPMENT, BUYER_ID, ORDER_ID, "open"),
        ]
    )
    invoices_: list[InvoiceFact] = field(
        default_factory=lambda: [
            InvoiceFact(
                INVOICE_ID, EXAMPLE_INVOICE, BUYER_ID, "USD", "partially_paid", "export",
                date(2026, 11, 22), Decimal("2205.00"),
            ),
            InvoiceFact(
                UNPAID_INVOICE_ID, "INV-UNPAID-1", BUYER_ID, "USD", "open", "export",
                date(2026, 11, 1), Decimal(0),
            ),
        ]
    )  # fmt: skip
    realisations_: list[RealisationFact] = field(default_factory=list)
    lcs_: list[tuple[uuid.UUID, str]] = field(default_factory=lambda: [(LC_ID, "LC-EXISTING-1")])
    lists_: list[tuple[uuid.UUID, str, str]] = field(
        default_factory=lambda: [(LIST_ID, "Existing list", "PRL-0001")]
    )
    terms_: list[tuple[uuid.UUID, str]] = field(default_factory=lambda: [(TERM_ID, "Net 60")])
    series_: list[SeriesFact] = field(default_factory=list)
    rates_: dict[tuple[str, date], Decimal] = field(default_factory=dict)
    parties_: list[Party] = field(
        default_factory=lambda: [
            party(BUYER_ID, EXAMPLE_COMPANY, "DE", tax="DE111111111"),
            party(OTHER_BUYER_ID, "Other Buyer Synthetic Ltd", "GB"),
            party(SUPPLIER_ID, "Spice Supplier Synthetic", "IN", roles=("supplier",)),
            party(ARCHIVED_ID, "Gone Buyer Synthetic", "US", archived=True),
        ]
    )

    async def products(self) -> list[ProductFact]:
        return self.products_

    async def product_units(self) -> list[tuple[uuid.UUID, str, Decimal]]:
        return []

    async def units(self) -> list[tuple[str, str, Decimal | None]]:
        return unit_rows()

    async def port_codes(self) -> frozenset[str]:
        return frozenset({"INNSA", "DEHAM", "AEJEA"})

    async def price_lists(self) -> list[tuple[uuid.UUID, str, str]]:
        return self.lists_

    async def payment_terms(self) -> list[tuple[uuid.UUID, str]]:
        return self.terms_

    async def orders(self) -> list[OrderFact]:
        return self.orders_

    async def order_lines(self) -> list[OrderLineFact]:
        return self.order_lines_

    async def shipments(self) -> list[ShipmentFact]:
        return self.shipments_

    async def invoices(self) -> list[InvoiceFact]:
        return self.invoices_

    async def realisations(self) -> list[RealisationFact]:
        return self.realisations_

    async def lc_numbers(self) -> list[tuple[uuid.UUID, str]]:
        return self.lcs_

    async def series(self) -> list[SeriesFact]:
        return self.series_

    async def manual_rates(self, quote: str) -> dict[tuple[str, date], Decimal]:
        return self.rates_

    async def parties_for_links(self) -> list[Party]:
        return self.parties_


@dataclass
class Recorder:
    """Every target service in one: records each call and answers with a new id."""

    calls: list[tuple[str, Any]] = field(default_factory=list)
    marks: list[tuple[ImportedSubject, uuid.UUID, list[int]]] = field(default_factory=list)
    fail_with: Exception | None = None

    def _new(self, name: str, data: Any) -> SimpleNamespace:
        if self.fail_with is not None:
            raise self.fail_with
        self.calls.append((name, data))
        return SimpleNamespace(
            id=uuid.uuid4(), version=1, ref=f"REF-{len(self.calls)}", name="x", shipment=None
        )

    # price lists
    async def create(self, data: Any, **kw: Any) -> Any:
        if isinstance(data, PriceListCreate):
            return self._new("price_list.create", data)
        if isinstance(data, ShipmentCreate):
            return self._new("shipment.create", (data, kw.get("ref")))
        assert isinstance(data, LCCreate)
        return self._new("lc.create", (data, kw.get("opening")))

    async def put_lines(self, list_id: uuid.UUID, data: PriceListLinesWrite, **kw: Any) -> Any:
        return self._new("price_list.lines", data)

    async def update(self, list_id: uuid.UUID, data: PriceListUpdate, **kw: Any) -> Any:
        return self._new("price_list.update", data)

    async def open_balance(self, data: Any) -> Any:
        name = {
            SalesOrderOpening: "order.open",
            InvoiceOpening: "invoice.open",
            RealisationOpening: "realisation.open",
        }[type(data)]
        return self._new(name, data)

    async def apply(self, shipment_id: uuid.UUID, proposal: Any, **kw: Any) -> Any:
        return self._new(f"shipment.{proposal.kind}", proposal)

    async def create_rate(self, data: FxRateCreate) -> Any:
        return self._new("fx.rate", data)

    async def mark(
        self, subject: ImportedSubject, subject_id: uuid.UUID, rows: Sequence[int]
    ) -> None:
        self.marks.append((subject, subject_id, list(rows)))

    def names(self) -> list[str]:
        return [n for n, _ in self.calls]

    def data(self, name: str) -> list[Any]:
        return [d for n, d in self.calls if n == name]


@dataclass
class World:
    lookup: FakeLookup = field(default_factory=FakeLookup)
    recorder: Recorder = field(default_factory=Recorder)
    country: str = "IN"
    base_currency: str = "INR"
    today: date = TODAY

    def kit(self) -> OpeningKit:
        async def workspace() -> WorkspaceFacts:
            return WorkspaceFacts(self.today, self.base_currency, self.country, 4)

        r = self.recorder
        return OpeningKit(
            lookup=self.lookup,
            parties=self.lookup,
            records=None,  # type: ignore[arg-type]
            audit=None,  # type: ignore[arg-type]
            workspace=workspace,
            price_lists=r,  # type: ignore[arg-type]
            sales_orders=r,  # type: ignore[arg-type]
            shipments=r,  # type: ignore[arg-type]
            invoices=r,  # type: ignore[arg-type]
            fx_rates=r,
            realisations=r,  # type: ignore[arg-type]
            lcs=r,  # type: ignore[arg-type]
        )

    async def importer(self, kind: ImportKind, filename: str = "book.xlsx") -> Any:
        imp = SimpleNamespace(id=uuid.uuid4(), kind=kind.value, filename=filename)
        importer = self.kit().importer(None, imp, self.recorder)  # type: ignore[arg-type]
        await importer.load()
        return importer


def example(kind: ImportKind, **changes: str | None) -> dict[ImportField, str]:
    """The template's example row with `changes` (None removes a value), as a person's data:
    the identity is replaced so it isn't the template's example any more."""
    spec = spec_for(kind)
    values = {f.field: f.example for f in spec.fields if f.example}
    values[spec.identity] = {
        ImportKind.PRICE_LISTS: "Spring list synthetic",
        ImportKind.OPEN_ORDERS: "OLD-SO-77",
        ImportKind.OPEN_SHIPMENTS: "OLD-EXP-501",
        ImportKind.OPEN_INVOICES: "OLD-INV-901",
        ImportKind.OPEN_REALISATIONS: "SWIFT-REF-7",
        ImportKind.OPEN_LCS: "LC-NEW-77",
    }[kind]
    for name, value in changes.items():
        target = ImportField(name)
        if value is None:
            values.pop(target, None)
        else:
            values[target] = value
    return values


def rows(*values: Values, start: int = 2, status: str = "pending") -> list[RowInput]:
    """Rows as the wizard holds them (`status="valid"` once validated, as a confirm sees them)."""
    from app.core.integration_constants import ImportRowStatus

    return [
        RowInput(number, dict(v), ImportRowStatus(status)) for number, v in enumerate(values, start)
    ]


def codes(decision: Decision) -> list[tuple[str | None, str]]:
    return [(e.field.value if e.field else None, e.code) for e in decision.errors]

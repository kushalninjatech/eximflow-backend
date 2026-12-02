"""What the open-balance importers read and whom they ask to create records (ADR 0112 §7).

Records are created only through their modules' own services; these protocols are the parts of
those services the importers call, so tests can stand in for them.
"""

from __future__ import annotations

import uuid
from collections.abc import Awaitable, Callable, Sequence
from dataclasses import dataclass
from datetime import date
from decimal import Decimal
from typing import Protocol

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
from app.schemas.letter_of_credit import LCCreate, LCOpening, LCRead
from app.schemas.orders import SalesOrderDetail, SalesOrderOpening
from app.schemas.payments import (
    FxRateCreate,
    FxRateRead,
    InvoiceDetail,
    InvoiceOpening,
    RealisationOpening,
    RealisationRead,
)
from app.schemas.price_list import (
    PriceListCreate,
    PriceListDetail,
    PriceListLinesWrite,
    PriceListUpdate,
)
from app.schemas.shipment import ShipmentCreate, ShipmentRead
from app.services.imports.importers import RecordMarker
from app.services.imports.opening.refs import WorkspaceFacts
from app.services.shipments.proposals import ShipmentProposal


class OpeningLookup(Protocol):
    async def products(self) -> list[ProductFact]: ...
    async def product_units(self) -> list[tuple[uuid.UUID, str, Decimal]]: ...
    async def units(self) -> list[tuple[str, str, Decimal | None]]: ...
    async def port_codes(self) -> frozenset[str]: ...
    async def price_lists(self) -> list[tuple[uuid.UUID, str, str]]: ...
    async def payment_terms(self) -> list[tuple[uuid.UUID, str]]: ...
    async def orders(self) -> list[OrderFact]: ...
    async def order_lines(self) -> list[OrderLineFact]: ...
    async def shipments(self) -> list[ShipmentFact]: ...
    async def invoices(self) -> list[InvoiceFact]: ...
    async def realisations(self) -> list[RealisationFact]: ...
    async def lc_numbers(self) -> list[tuple[uuid.UUID, str]]: ...
    async def series(self) -> list[SeriesFact]: ...
    async def manual_rates(self, quote: str) -> dict[tuple[str, date], Decimal]: ...


class PartySource(Protocol):
    async def parties_for_links(self) -> list[Party]: ...


class PriceLists(Protocol):
    async def create(self, data: PriceListCreate) -> PriceListDetail: ...

    async def put_lines(
        self, list_id: uuid.UUID, data: PriceListLinesWrite, *, expected_version: int
    ) -> PriceListDetail: ...

    async def update(
        self, list_id: uuid.UUID, data: PriceListUpdate, *, expected_version: int
    ) -> PriceListDetail: ...


class SalesOrders(Protocol):
    async def open_balance(self, data: SalesOrderOpening) -> SalesOrderDetail: ...


class Applied(Protocol):
    @property
    def shipment(self) -> ShipmentRead: ...


class Shipments(Protocol):
    async def create(self, data: ShipmentCreate, *, ref: str | None = None) -> ShipmentRead: ...

    async def apply(
        self,
        shipment_id: uuid.UUID,
        proposal: ShipmentProposal,
        *,
        expected_version: int | None = None,
    ) -> Applied: ...


class Invoices(Protocol):
    async def open_balance(self, data: InvoiceOpening) -> InvoiceDetail: ...


class FxRates(Protocol):
    async def create_rate(self, data: FxRateCreate) -> FxRateRead: ...


class Realisations(Protocol):
    async def open_balance(self, data: RealisationOpening) -> RealisationRead: ...


class LettersOfCredit(Protocol):
    async def create(self, data: LCCreate, *, opening: LCOpening | None = None) -> LCRead: ...


@dataclass(frozen=True)
class OpeningContext:
    """One pass of an open-balance import: what rows link to and where a record goes."""

    lookup: OpeningLookup
    parties: PartySource
    marker: RecordMarker
    workspace: Callable[[], Awaitable[WorkspaceFacts]]
    filename: str


def numbers(rows: Sequence[int]) -> str:
    return ", ".join(str(n) for n in rows)

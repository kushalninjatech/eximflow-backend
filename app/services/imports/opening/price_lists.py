"""`price_lists`: a row is a price line; rows with the same list name are one list (ADR 0112).

Created through `PriceListService`: the list as a draft, its whole grid in one save (products,
units and breaks checked by the service, ADR 0083 §4), then activated unless the sheet says no.
A live list with the same name is a duplicate.
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from datetime import date
from decimal import Decimal

from pydantic import ValidationError

from app.core.exceptions import UnprocessableError
from app.core.integration_constants import ImportedSubject, ImportField, ImportKind
from app.core.order_constants import IncotermCode
from app.core.pricing_constants import PriceListStatus
from app.schemas.price_list import (
    PriceBreakWrite,
    PriceListCreate,
    PriceListLinesWrite,
    PriceListLineWrite,
    PriceListUpdate,
)
from app.services.imports.importers import RecordMarker
from app.services.imports.kinds import spec_for
from app.services.imports.links import PartyDirectory
from app.services.imports.opening.context import OpeningContext, PriceLists
from app.services.imports.opening.grouped import GroupedImporter, Lines
from app.services.imports.opening.loading import line_unit, load_parties, load_products
from app.services.imports.opening.reader import RowReader
from app.services.imports.opening.refs import (
    ProductDirectory,
    ProductRef,
    number_key,
    resolve_buyer,
)
from app.services.imports.values import RowError, row_error

F = ImportField


@dataclass(frozen=True)
class ListHeader:
    name: str
    currency: str
    incoterm: IncotermCode | None
    incoterm_place: str | None
    valid_from: date | None
    valid_to: date | None
    buyer_id: uuid.UUID | None
    countries: tuple[str, ...]
    active: bool


@dataclass(frozen=True)
class PriceLine:
    product: ProductRef
    unit: str
    moq: Decimal | None
    unit_price: Decimal
    breaks: tuple[tuple[Decimal, Decimal], ...]
    notes: str | None


class PriceListImporter(GroupedImporter[ListHeader, PriceLine]):
    duplicate_code = "price_list_name"

    def __init__(self, ctx: OpeningContext, price_lists: PriceLists, marker: RecordMarker) -> None:
        super().__init__(spec_for(ImportKind.PRICE_LISTS), marker)
        self._ctx = ctx
        self._lists = price_lists
        self._products = ProductDirectory(())
        self._parties = PartyDirectory(())
        self._existing: dict[str, tuple[uuid.UUID, str]] = {}

    async def load(self) -> None:
        self._products = await load_products(self._ctx)
        self._parties = await load_parties(self._ctx)
        self._existing = {
            number_key(name): (list_id, f"{ref} {name}")
            for list_id, name, ref in await self._ctx.lookup.price_lists()
        }

    def check_header(self, reader: RowReader) -> ListHeader | None:
        name = reader.text(F.PRICE_LIST_NAME, required=True, max_len=200)
        currency = reader.currency(F.CURRENCY, required=True)
        incoterm = reader.incoterm(F.INCOTERM)
        place = reader.text(F.INCOTERM_PLACE, max_len=200)
        valid_from = reader.date(F.VALID_FROM)
        valid_to = reader.date(F.VALID_TO)
        if valid_from and valid_to and valid_to < valid_from:
            reader.fail(F.VALID_TO, "date_order", other=f"Valid from ({valid_from:%d/%m/%Y})")
        buyer_id: uuid.UUID | None = None
        if reader.has(F.BUYER) or reader.has(F.BUYER_TAX_ID):
            buyer = resolve_buyer(self._parties, reader, what="price list")
            buyer_id = buyer.party_id if buyer is not None else None
        countries = reader.countries(F.COUNTRIES)
        active = reader.boolean(F.ACTIVE, default=True)
        if reader.errors or name is None or currency is None:
            return None
        return ListHeader(
            name,
            currency,
            incoterm,
            place,
            valid_from,
            valid_to,
            buyer_id,
            tuple(countries),
            active,
        )

    def check_line(self, reader: RowReader, header: ListHeader | None) -> PriceLine | None:
        sku = reader.text(F.SKU, required=True, max_len=64)
        product: ProductRef | None = None
        if sku is not None:
            found = self._products.resolve(sku)
            if isinstance(found, RowError):
                reader.errors.append(found)
            else:
                product = found
        unit = line_unit(reader, product) if product is not None else None
        moq = reader.quantity(F.MOQ)
        price = reader.price(F.UNIT_PRICE, required=True)
        breaks = reader.breaks(F.PRICE_BREAKS)
        if moq is not None and any(q <= moq for q, _ in breaks):
            reader.fail(F.PRICE_BREAKS, "breaks_below_moq", moq=format(moq.normalize(), "f"))
        if any(p.as_tuple().exponent < -4 for _, p in breaks):  # type: ignore[operator]
            reader.fail(F.PRICE_BREAKS, "out_of_range", low=0, high="4 decimals")
        notes = reader.text(F.NOTES, max_len=500)
        if product is None or unit is None or price is None or reader.errors:
            return None
        return PriceLine(product, unit, moq, price, tuple(breaks), notes)

    def check_group(self, header: ListHeader, lines: Lines[PriceLine]) -> dict[int, list[RowError]]:
        seen: dict[tuple[uuid.UUID, str], int] = {}
        out: dict[int, list[RowError]] = {}
        for number, line in lines:
            key = (line.product.id, line.unit)
            if key in seen:
                out[number] = [row_error(F.SKU, "line_duplicate", row=seen[key], what="price list")]
            else:
                seen[key] = number
        return out

    def existing(self, value: str) -> tuple[uuid.UUID, str] | None:
        return self._existing.get(number_key(value))

    async def create(
        self, header: ListHeader, lines: Lines[PriceLine]
    ) -> tuple[ImportedSubject, uuid.UUID]:
        try:
            data = PriceListCreate(
                name=header.name,
                currency=header.currency,
                incoterm=header.incoterm,
                incoterm_place=header.incoterm_place,
                valid_from=header.valid_from,
                valid_to=header.valid_to,
                buyer_ids=[header.buyer_id] if header.buyer_id else None,
                countries=list(header.countries) or None,
            )
            grid = PriceListLinesWrite(
                lines=[
                    PriceListLineWrite(
                        product_id=line.product.id,
                        unit=line.unit,
                        moq=line.moq,
                        unit_price=line.unit_price,
                        breaks=[
                            PriceBreakWrite(min_quantity=q, unit_price=p) for q, p in line.breaks
                        ],
                        notes=line.notes,
                    )
                    for _, line in lines
                ]
            )
        except ValidationError as exc:  # pragma: no cover - the row checks cover these
            raise UnprocessableError(str(exc.errors()[0].get("msg", "invalid"))) from exc
        created = await self._lists.create(data)
        saved = await self._lists.put_lines(created.id, grid, expected_version=created.version)
        if header.active:
            await self._lists.update(
                created.id,
                PriceListUpdate(status=PriceListStatus.ACTIVE),
                expected_version=saved.version,
            )
        self._existing[number_key(header.name)] = (created.id, f"{created.ref} {created.name}")
        return ImportedSubject.PRICE_LIST, created.id

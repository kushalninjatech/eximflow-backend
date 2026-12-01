"""Loading what open-balance rows link to (ADR 0112 §3), shared by the importers."""

from __future__ import annotations

from collections.abc import Sequence

from app.core.integration_constants import ImportField
from app.models.party import Party
from app.services.imports.links import PartyDirectory, PartyRef
from app.services.imports.opening.context import OpeningContext
from app.services.imports.opening.reader import RowReader
from app.services.imports.opening.refs import ProductDirectory, ProductRef, converters
from app.services.product_units import UnitConverter

F = ImportField


def party_refs(parties: Sequence[Party]) -> list[PartyRef]:
    return [
        PartyRef(
            id=p.id,
            legal_name=p.legal_name,
            display_name=p.display_name,
            country=p.country,
            tax_ids=tuple(str(t.get("value", "")) for t in p.tax_ids),
            archived=p.archived_at is not None,
            roles=tuple(p.roles),
        )
        for p in parties
    ]


async def load_products(ctx: OpeningContext) -> ProductDirectory:
    facts, typed = converters(await ctx.lookup.units(), await ctx.lookup.product_units())
    return ProductDirectory(
        ProductRef(
            p.id,
            p.sku,
            p.name,
            p.unit,
            p.archived,
            UnitConverter(p.unit, typed.get(p.id, {}), facts),
        )
        for p in await ctx.lookup.products()
    )


async def load_parties(ctx: OpeningContext) -> PartyDirectory:
    return PartyDirectory(party_refs(list(await ctx.parties.parties_for_links())))


def line_unit(reader: RowReader, product: ProductRef) -> str | None:
    """The row's unit (blank: the product's), which must convert to the product's unit."""
    unit = reader.unit(F.UNIT)
    if reader.has(F.UNIT) and unit is None:
        return None
    unit = unit or product.unit
    if product.converter.factor(unit) is None:
        reader.fail(F.UNIT, "unit_not_convertible", value=unit, unit=product.unit)
        return None
    return unit

"""The export tariff code of products for one country (ADR 0138): the product's classification for
that country (ADR 0082) when it has one, else its HS code. One query for any number of products,
in the caller's RLS session."""

from __future__ import annotations

import uuid
from collections.abc import Sequence
from dataclasses import dataclass

from sqlalchemy import and_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.product import Product
from app.models.product_catalog import ProductClassification


@dataclass(frozen=True, slots=True)
class ProductCode:
    export_code: str | None
    hs_code: str | None


class TariffCodeRepository:
    def __init__(self, db: AsyncSession) -> None:
        self.db = db

    async def export_codes(
        self, product_ids: Sequence[uuid.UUID], country: str | None
    ) -> dict[uuid.UUID, ProductCode]:
        ids = sorted(set(product_ids))
        if not ids:
            return {}
        stmt = (
            select(Product.id, ProductClassification.export_code, Product.hs_code)
            .outerjoin(
                ProductClassification,
                and_(
                    ProductClassification.product_id == Product.id,
                    ProductClassification.country == (country or ""),
                ),
            )
            .where(Product.id.in_(ids))
        )
        return {
            row[0]: ProductCode(export_code=row[1], hs_code=row[2])
            for row in (await self.db.execute(stmt)).all()
        }

"""Product and DG data access (tenant-scoped)."""

from __future__ import annotations

import uuid

from sqlalchemy import func, or_, select

from app.models.product import Product, ProductDGInfo
from app.repositories.base import BaseRepository


class ProductRepository(BaseRepository[Product]):
    model = Product

    async def get_live(self, product_id: uuid.UUID, *, lock: bool = False) -> Product | None:
        stmt = select(Product).where(Product.id == product_id, Product.archived_at.is_(None))
        if lock:
            stmt = stmt.with_for_update()
        return (await self.db.execute(stmt)).scalar_one_or_none()

    async def get_by_sku(self, sku: str) -> Product | None:
        stmt = select(Product).where(Product.sku == sku, Product.archived_at.is_(None))
        return (await self.db.execute(stmt)).scalar_one_or_none()

    async def search(
        self,
        *,
        category: str | None,
        is_dg: bool | None,
        q: str | None,
        cursor: str | None,
        limit: int | None,
        include_archived: bool = False,
    ) -> tuple[list[Product], str | None]:
        stmt = select(Product)
        if not include_archived:
            stmt = stmt.where(Product.archived_at.is_(None))
        if category:
            stmt = stmt.where(Product.category == category)
        if is_dg is not None:
            stmt = stmt.where(Product.is_dg.is_(is_dg))
        if q:
            pattern = f"%{q.strip()}%"
            stmt = stmt.where(
                or_(
                    Product.name.ilike(pattern),
                    Product.sku.ilike(pattern),
                    Product.hs_code.startswith(q.strip()),
                    func.similarity(Product.name, q) > 0.3,
                )
            )
        return await self.page(stmt, sort=[Product.name, Product.id], cursor=cursor, limit=limit)


class ProductDGRepository(BaseRepository[ProductDGInfo]):
    model = ProductDGInfo

    async def for_product(self, product_id: uuid.UUID) -> ProductDGInfo | None:
        stmt = select(ProductDGInfo).where(ProductDGInfo.product_id == product_id)
        return (await self.db.execute(stmt)).scalar_one_or_none()

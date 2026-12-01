"""Past quotation and order prices of a product, by buyer (PRD-03h, ADR 0082). Read-only.

Prices to customers are visible to every reader of orders (ADR 0025); no costs or margins appear
here.
"""

from __future__ import annotations

import uuid
from datetime import date

from app.core import copy
from app.core.exceptions import NotFoundError
from app.core.pricing_constants import PriceHistoryKind
from app.repositories.price_history import PriceHistoryFilter, PriceHistoryRepository
from app.repositories.product import ProductRepository
from app.schemas.product_catalog import BuyerPriceSummary, PriceHistoryEntry, PriceHistoryPage


class PriceHistoryService:
    def __init__(self, products: ProductRepository, history: PriceHistoryRepository) -> None:
        self._products = products
        self._history = history

    async def history(
        self,
        product_id: uuid.UUID,
        *,
        buyer_id: uuid.UUID | None = None,
        currency: str | None = None,
        kind: PriceHistoryKind | None = None,
        priced_from: date | None = None,
        priced_to: date | None = None,
        include_drafts: bool = False,
        cursor: str | None = None,
        limit: int | None = None,
    ) -> PriceHistoryPage:
        f = PriceHistoryFilter(
            product_id=product_id,
            buyer_id=buyer_id,
            currency=currency,
            kind=kind,
            priced_from=priced_from,
            priced_to=priced_to,
            include_drafts=include_drafts,
        )
        if await self._products.get(f.product_id) is None:
            raise NotFoundError(
                copy.PRODUCT_CATALOG["product_not_found"],
                context={"product_id": str(f.product_id)},
            )
        rows, next_cursor = await self._history.page(f, cursor=cursor, limit=limit)
        buyers = await self._history.buyers(f)
        return PriceHistoryPage(
            items=[
                PriceHistoryEntry(
                    kind=r.kind,
                    document_id=r.document_id,
                    line_id=r.line_id,
                    ref=r.ref,
                    revision=r.revision,
                    status=r.status,
                    status_label=copy.ORDER_STATUS_LABELS.get(r.status, r.status),
                    buyer_id=r.buyer_id,
                    buyer_name=r.buyer_name,
                    priced_at=r.priced_at,
                    currency=r.currency,
                    incoterm=r.incoterm,
                    incoterm_place=r.incoterm_place,
                    quantity=r.quantity,
                    unit=r.unit,
                    unit_price=r.unit_price,
                    discount_pct=r.discount_pct,
                )
                for r in rows
            ],
            next_cursor=next_cursor,
            buyers=[
                BuyerPriceSummary(
                    buyer_id=b.buyer_id,
                    buyer_name=b.buyer_name,
                    currency=b.currency,
                    unit=b.unit,
                    count=b.count,
                    last_price=b.last_price,
                    last_ref=b.last_ref,
                    last_priced_at=b.last_priced_at,
                    min_price=b.min_price,
                    max_price=b.max_price,
                )
                for b in buyers
            ],
        )

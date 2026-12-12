"""Data access for origin worksheets (ADR 0287). Tenant-scoped by RLS. Worksheets follow the
product, which is master data and not entity-scoped (ADR 0130)."""

from __future__ import annotations

import builtins
import uuid
from collections.abc import Collection
from datetime import date  # --- #686

from sqlalchemy import or_, select  # --- #686

from app.models.document import Document
from app.models.origin import OriginWorksheet
from app.models.party import Party
from app.models.product import Product
from app.repositories.base import BaseRepository


class OriginWorksheetRepository(BaseRepository[OriginWorksheet]):
    model = OriginWorksheet

    async def get_one(
        self, worksheet_id: uuid.UUID, *, lock: bool = False
    ) -> OriginWorksheet | None:
        """A worksheet, archived ones included (earlier revisions stay readable)."""
        stmt = select(OriginWorksheet).where(OriginWorksheet.id == worksheet_id)
        if lock:
            stmt = stmt.with_for_update()
        return (await self.db.execute(stmt)).scalar_one_or_none()

    async def for_product(
        self,
        product_id: uuid.UUID,
        *,
        agreement_code: str | None,
        include_archived: bool,
        cursor: str | None,
        limit: int | None,
    ) -> tuple[builtins.list[OriginWorksheet], str | None]:
        """The product's worksheets, newest first."""
        stmt = select(OriginWorksheet).where(OriginWorksheet.product_id == product_id)
        if not include_archived:
            stmt = stmt.where(OriginWorksheet.archived_at.is_(None))
        if agreement_code is not None:
            stmt = stmt.where(OriginWorksheet.agreement_code == agreement_code)
        return await self.page(
            stmt,
            sort=[OriginWorksheet.created_at, OriginWorksheet.id],
            cursor=cursor,
            limit=limit,
            descending=True,
        )

    async def product(self, product_id: uuid.UUID) -> Product | None:
        """The product, archived or not."""
        return (
            await self.db.execute(select(Product).where(Product.id == product_id))
        ).scalar_one_or_none()

    async def live_party_ids(self, ids: Collection[uuid.UUID]) -> set[uuid.UUID]:
        """Which of `ids` are parties of this workspace that aren't archived."""
        if not ids:
            return set()
        stmt = select(Party.id).where(Party.id.in_(list(ids)), Party.archived_at.is_(None))
        return set((await self.db.execute(stmt)).scalars())

    async def live_document_ids(self, ids: Collection[uuid.UUID]) -> set[uuid.UUID]:
        """Which of `ids` are documents of this workspace that aren't archived."""
        if not ids:
            return set()
        stmt = select(Document.id).where(Document.id.in_(list(ids)), Document.archived_at.is_(None))
        return set((await self.db.execute(stmt)).scalars())

    # --- #686 preferential CoO draft: the worksheet behind a criterion (ADR 0713)
    async def confirmed_for(
        self, product_ids: Collection[uuid.UUID], agreement_code: str, on: date
    ) -> dict[uuid.UUID, OriginWorksheet]:
        """Each product's latest confirmed, passing worksheet under the agreement that is valid on
        `on` (archived revisions never count)."""
        if not product_ids:
            return {}
        stmt = (
            select(OriginWorksheet)
            .where(
                OriginWorksheet.product_id.in_(list(product_ids)),
                OriginWorksheet.agreement_code == agreement_code,
                OriginWorksheet.confirmed_at.is_not(None),
                OriginWorksheet.result_status == "pass",
                OriginWorksheet.archived_at.is_(None),
                OriginWorksheet.valid_from <= on,
                or_(OriginWorksheet.valid_to.is_(None), OriginWorksheet.valid_to >= on),
            )
            .order_by(OriginWorksheet.revision_no.desc(), OriginWorksheet.created_at.desc())
        )
        found: dict[uuid.UUID, OriginWorksheet] = {}
        for sheet in (await self.db.execute(stmt)).scalars():
            found.setdefault(sheet.product_id, sheet)
        return found

    # --- end #686

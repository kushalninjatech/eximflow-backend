"""Letters of credit, their parsed documents/conditions and amendments (tenant-scoped)."""

from __future__ import annotations

import uuid
from collections.abc import Sequence

from sqlalchemy import delete, select

from app.models.letter_of_credit import (
    LCAmendment,
    LCCondition,
    LCRequiredDocument,
    LetterOfCredit,
)
from app.repositories.base import BaseRepository


class LetterOfCreditRepository(BaseRepository[LetterOfCredit]):
    model = LetterOfCredit

    async def get_by_number(self, lc_number: str) -> LetterOfCredit | None:
        stmt = select(LetterOfCredit).where(LetterOfCredit.lc_number == lc_number)
        return (await self.db.execute(stmt)).scalar_one_or_none()

    async def search(
        self,
        *,
        shipment_id: uuid.UUID | None,
        status: str | None,
        cursor: str | None,
        limit: int | None,
    ) -> tuple[list[LetterOfCredit], str | None]:
        stmt = select(LetterOfCredit)
        if shipment_id is not None:
            stmt = stmt.where(LetterOfCredit.shipment_id == shipment_id)
        if status:
            stmt = stmt.where(LetterOfCredit.status == status)
        return await self.page(
            stmt,
            sort=[LetterOfCredit.created_at, LetterOfCredit.id],
            cursor=cursor,
            limit=limit,
            descending=True,
        )


class LCRequiredDocumentRepository(BaseRepository[LCRequiredDocument]):
    model = LCRequiredDocument

    async def for_lc(self, lc_id: uuid.UUID) -> list[LCRequiredDocument]:
        stmt = (
            select(LCRequiredDocument)
            .where(LCRequiredDocument.lc_id == lc_id)
            .order_by(LCRequiredDocument.position)
        )
        return list((await self.db.execute(stmt)).scalars())

    async def replace(self, lc_id: uuid.UUID, rows: Sequence[LCRequiredDocument]) -> None:
        await self.db.execute(delete(LCRequiredDocument).where(LCRequiredDocument.lc_id == lc_id))
        self.db.add_all(rows)
        await self.db.flush()


class LCConditionRepository(BaseRepository[LCCondition]):
    model = LCCondition

    async def for_lc(self, lc_id: uuid.UUID) -> list[LCCondition]:
        stmt = select(LCCondition).where(LCCondition.lc_id == lc_id).order_by(LCCondition.position)
        return list((await self.db.execute(stmt)).scalars())

    async def replace(self, lc_id: uuid.UUID, rows: Sequence[LCCondition]) -> None:
        await self.db.execute(delete(LCCondition).where(LCCondition.lc_id == lc_id))
        self.db.add_all(rows)
        await self.db.flush()


class LCAmendmentRepository(BaseRepository[LCAmendment]):
    model = LCAmendment

    async def for_lc(self, lc_id: uuid.UUID) -> list[LCAmendment]:
        stmt = (
            select(LCAmendment).where(LCAmendment.lc_id == lc_id).order_by(LCAmendment.amendment_no)
        )
        return list((await self.db.execute(stmt)).scalars())

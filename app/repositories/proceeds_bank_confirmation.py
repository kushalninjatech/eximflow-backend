"""The bank's view per export shipping bill (#884): the one current confirmation of a bill (locked
for a replace) and the declaration's legal entity. The session's entity filter (ADR 0130) keeps a
restricted member to their entities."""

from __future__ import annotations

import uuid

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError

from app.models.customs import CustomsDeclaration
from app.models.proceeds_bank_confirmation import ProceedsBankConfirmation
from app.repositories.base import BaseRepository


class ProceedsBankConfirmationRepository(BaseRepository[ProceedsBankConfirmation]):
    model = ProceedsBankConfirmation

    async def get_for_declaration(
        self, declaration_id: uuid.UUID, *, lock: bool = False
    ) -> ProceedsBankConfirmation | None:
        stmt = select(ProceedsBankConfirmation).where(
            ProceedsBankConfirmation.customs_declaration_id == declaration_id
        )
        if lock:
            stmt = stmt.with_for_update()
        return (await self.db.execute(stmt)).scalar_one_or_none()

    async def declaration_entity(self, declaration_id: uuid.UUID) -> uuid.UUID | None:
        stmt = select(CustomsDeclaration.entity_id).where(CustomsDeclaration.id == declaration_id)
        return (await self.db.execute(stmt)).scalar_one_or_none()

    async def insert(self, row: ProceedsBankConfirmation) -> bool:
        """Insert the bill's first confirmation; False when another request just inserted one
        (the unique index on tenant and declaration), leaving the transaction usable."""
        try:
            async with self.db.begin_nested():
                self.db.add(row)
                await self.db.flush()
        except IntegrityError:
            return False
        await self.db.refresh(row)
        return True

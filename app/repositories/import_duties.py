"""Duty line writes for the duty computation (#93): replace what the pack computed, keep what a
person entered."""

from __future__ import annotations

import builtins
import uuid
from collections.abc import Sequence

from sqlalchemy import delete, select

from app.core.constants import DutySource
from app.models.customs import CustomsDeclarationLine
from app.models.import_side import CustomsDutyLine
from app.repositories.import_side import CustomsDutyLineRepository


class DutyComputeRepository(CustomsDutyLineRepository):
    async def delete_pack_rows(self, declaration_id: uuid.UUID) -> None:
        """Remove the computed (`source = pack`) rows of every line of the declaration."""
        line_ids = select(CustomsDeclarationLine.id).where(
            CustomsDeclarationLine.declaration_id == declaration_id
        )
        await self.db.execute(
            delete(CustomsDutyLine)
            .where(
                CustomsDutyLine.source == DutySource.PACK.value,
                CustomsDutyLine.declaration_line_id.in_(line_ids),
            )
            .execution_options(synchronize_session="fetch")
        )

    async def add_all(self, rows: Sequence[CustomsDutyLine]) -> None:
        self.db.add_all(rows)
        await self.db.flush()

    async def fresh_for_declaration(
        self, declaration_id: uuid.UUID
    ) -> builtins.list[CustomsDutyLine]:
        """The declaration's duty lines as stored, reloaded (an update expires `updated_at`)."""
        stmt = (
            select(CustomsDutyLine)
            .join(
                CustomsDeclarationLine,
                CustomsDeclarationLine.id == CustomsDutyLine.declaration_line_id,
            )
            .where(CustomsDeclarationLine.declaration_id == declaration_id)
            .order_by(CustomsDeclarationLine.line_no, CustomsDutyLine.position, CustomsDutyLine.id)
            .execution_options(populate_existing=True)
        )
        return list((await self.db.execute(stmt)).scalars())

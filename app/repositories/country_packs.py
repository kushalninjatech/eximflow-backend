"""The destination country packs a workspace enabled (ADR 0105), tenant-scoped by RLS."""

from __future__ import annotations

import builtins
from collections.abc import Sequence

from sqlalchemy import delete, select

from app.models.country_pack import WorkspaceCountryPack
from app.repositories.base import BaseRepository


class WorkspaceCountryPackRepository(BaseRepository[WorkspaceCountryPack]):
    model = WorkspaceCountryPack

    async def codes(self) -> builtins.list[str]:
        stmt = select(WorkspaceCountryPack.pack_code).order_by(WorkspaceCountryPack.pack_code)
        return list((await self.db.execute(stmt)).scalars())

    async def remove(self, codes: Sequence[str]) -> None:
        if codes:
            await self.db.execute(
                delete(WorkspaceCountryPack).where(WorkspaceCountryPack.pack_code.in_(codes))
            )

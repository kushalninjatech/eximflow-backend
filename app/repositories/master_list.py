"""Master-list entries (SET-10; ADR 0255) and the standard codes they must not shadow."""

from __future__ import annotations

import builtins
import uuid

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.master_list_constants import EntryKind
from app.models.master_list import MasterListEntry
from app.models.reference import Country, PackageType, Port, Unit
from app.repositories.base import BaseRepository


class MasterListRepository(BaseRepository[MasterListEntry]):
    model = MasterListEntry

    async def get_of_kind(
        self, entry_id: uuid.UUID, kind: EntryKind, *, lock: bool = False
    ) -> MasterListEntry | None:
        stmt = select(MasterListEntry).where(
            MasterListEntry.id == entry_id, MasterListEntry.kind == kind.value
        )
        if lock:
            stmt = stmt.with_for_update()
        return (await self.db.execute(stmt)).scalar_one_or_none()

    async def live_with_code(
        self, kind: EntryKind, code: str, *, exclude: uuid.UUID | None = None
    ) -> MasterListEntry | None:
        stmt = select(MasterListEntry).where(
            MasterListEntry.kind == kind.value,
            MasterListEntry.code == code,
            MasterListEntry.archived_at.is_(None),
        )
        if exclude is not None:
            stmt = stmt.where(MasterListEntry.id != exclude)
        return (await self.db.execute(stmt)).scalar_one_or_none()

    async def search(
        self, kind: EntryKind, *, include_archived: bool, cursor: str | None, limit: int | None
    ) -> tuple[builtins.list[MasterListEntry], str | None]:
        stmt = select(MasterListEntry).where(MasterListEntry.kind == kind.value)
        if not include_archived:
            stmt = stmt.where(MasterListEntry.archived_at.is_(None))
        return await self.page(
            stmt, sort=[MasterListEntry.code, MasterListEntry.id], cursor=cursor, limit=limit
        )


# --- #47 custom units convert


async def custom_unit_entries(db: AsyncSession) -> builtins.list[MasterListEntry]:
    """Every custom unit of the session's tenant, live and archived (RLS scopes the tenant)."""
    stmt = (
        select(MasterListEntry)
        .where(MasterListEntry.kind == EntryKind.UNIT.value)
        .order_by(MasterListEntry.code, MasterListEntry.archived_at.asc().nulls_first())
    )
    return builtins.list((await db.execute(stmt)).scalars())


class StandardCodeRepository:
    """Read-only lookups in the global reference tables."""

    def __init__(self, db: AsyncSession) -> None:
        self.db = db

    async def _has(self, model: type[Unit | PackageType | Port | Country], key: str) -> bool:
        return (await self.db.get(model, key)) is not None

    async def is_standard(self, kind: EntryKind, code: str) -> bool:
        """The code of a UN/ECE Rec 20 unit, a Rec 21 package type or a UN/LOCODE."""
        if kind is EntryKind.UNIT:
            return await self._has(Unit, code)
        if kind is EntryKind.PACKAGE_TYPE:
            return await self._has(PackageType, code)
        return await self._has(Port, code)

    async def unit_kind_of(self, code: str) -> str | None:
        unit = await self.db.get(Unit, code)
        return None if unit is None else str(unit.kind)

    async def port_exists(self, unlocode: str) -> bool:
        return await self._has(Port, unlocode)

    async def country_exists(self, iso2: str) -> bool:
        return await self._has(Country, iso2)


# --- #894 custom package types

from collections.abc import Sequence  # noqa: E402


async def custom_package_type_entries(
    db: AsyncSession, codes: Sequence[str]
) -> builtins.list[MasterListEntry]:
    """Custom package types of the session's tenant with these codes, live and archived
    (ordered by code, live first, then archived_at descending)."""
    if not codes:
        return []
    stmt = (
        select(MasterListEntry)
        .where(
            MasterListEntry.kind == EntryKind.PACKAGE_TYPE.value,
            MasterListEntry.code.in_(builtins.list(codes)),
        )
        .order_by(MasterListEntry.code, MasterListEntry.archived_at.desc().nulls_first())
    )
    return builtins.list((await db.execute(stmt)).scalars())

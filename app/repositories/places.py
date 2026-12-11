"""The workspace's own places for the picker (`master_list_entries`, kind 'place')."""

from __future__ import annotations

import builtins

from sqlalchemy import or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.master_list_constants import EntryKind
from app.models.master_list import MasterListEntry


async def search_custom_places(
    db: AsyncSession, *, q: str | None, country: str | None, limit: int
) -> builtins.list[MasterListEntry]:
    """Live custom places of the session's tenant (kind='place', archived_at IS NULL), filtered
    by q/country, ordered by code, id; at most `limit`. Tenant scope comes from RLS."""
    stmt = select(MasterListEntry).where(
        MasterListEntry.kind == EntryKind.PLACE.value, MasterListEntry.archived_at.is_(None)
    )
    if q:
        stmt = stmt.where(
            or_(
                MasterListEntry.code.startswith(q.upper(), autoescape=True),
                MasterListEntry.name.icontains(q, autoescape=True),
            )
        )
    if country:
        stmt = stmt.where(MasterListEntry.country_code == country.upper())
    stmt = stmt.order_by(MasterListEntry.code, MasterListEntry.id).limit(limit)
    return list((await db.execute(stmt)).scalars())

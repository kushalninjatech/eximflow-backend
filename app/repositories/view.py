"""View preferences and saved views (tenant-scoped through RLS; per user in the service)."""

from __future__ import annotations

import uuid

from sqlalchemy import or_, select

from app.models.view import SavedView, ViewPreference
from app.repositories.base import BaseRepository


class ViewPreferenceRepository(BaseRepository[ViewPreference]):
    model = ViewPreference

    async def for_user(
        self, user_id: uuid.UUID, page: str, *, lock: bool = False
    ) -> ViewPreference | None:
        stmt = select(ViewPreference).where(
            ViewPreference.user_id == user_id, ViewPreference.page == page
        )
        if lock:
            stmt = stmt.with_for_update()
        return (await self.db.execute(stmt)).scalar_one_or_none()

    async def team_default(self, page: str, *, lock: bool = False) -> ViewPreference | None:
        stmt = select(ViewPreference).where(
            ViewPreference.user_id.is_(None), ViewPreference.page == page
        )
        if lock:
            stmt = stmt.with_for_update()
        return (await self.db.execute(stmt)).scalar_one_or_none()


class SavedViewRepository(BaseRepository[SavedView]):
    model = SavedView

    async def visible_to(self, user_id: uuid.UUID, page: str | None) -> list[SavedView]:
        """The user's own views and the team's, team first, then by name."""
        stmt = select(SavedView).where(
            or_(SavedView.owner_user_id == user_id, SavedView.scope == "team"),
            SavedView.archived_at.is_(None),
        )
        if page is not None:
            stmt = stmt.where(SavedView.page == page)
        stmt = stmt.order_by((SavedView.scope == "team").desc(), SavedView.name, SavedView.id)
        return list((await self.db.execute(stmt)).scalars())

    async def get_visible(
        self, view_id: uuid.UUID, user_id: uuid.UUID, *, lock: bool = False
    ) -> SavedView | None:
        stmt = select(SavedView).where(
            SavedView.id == view_id,
            SavedView.archived_at.is_(None),
            or_(SavedView.owner_user_id == user_id, SavedView.scope == "team"),
        )
        if lock:
            stmt = stmt.with_for_update()
        return (await self.db.execute(stmt)).scalar_one_or_none()

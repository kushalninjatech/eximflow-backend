"""The workspace's AI settings row (tenant-scoped, RLS). At most one row per tenant."""

from __future__ import annotations

import uuid
from collections.abc import Collection

from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert

from app.core.ids import new_id
from app.models.ai_workspace_settings import AIWorkspaceSettings
from app.models.platform_access import CustomRole
from app.repositories.base import BaseRepository


class AIWorkspaceSettingsRepository(BaseRepository[AIWorkspaceSettings]):
    model = AIWorkspaceSettings

    async def current(self, *, lock: bool = False) -> AIWorkspaceSettings | None:
        """The tenant's row, or None while it still runs on the defaults."""
        stmt = select(AIWorkspaceSettings)
        if lock:
            stmt = stmt.with_for_update()
        return (await self.db.execute(stmt)).scalar_one_or_none()

    async def get_or_create_locked(
        self, *, tenant_id: uuid.UUID, actor_id: uuid.UUID | None
    ) -> AIWorkspaceSettings:
        """The tenant's row, locked; created with the defaults when missing (race-safe)."""
        await self.db.execute(
            insert(AIWorkspaceSettings)
            .values(id=new_id(), tenant_id=tenant_id, version=1, updated_by=actor_id)
            .on_conflict_do_nothing(index_elements=["tenant_id"])
        )
        row = await self.current(lock=True)
        assert row is not None
        return row

    async def existing_custom_role_ids(self, ids: Collection[uuid.UUID]) -> set[uuid.UUID]:
        """Those of `ids` that are live (not archived) custom roles of this tenant (RLS)."""
        if not ids:
            return set()
        stmt = select(CustomRole.id).where(CustomRole.id.in_(ids), CustomRole.archived_at.is_(None))
        return set((await self.db.execute(stmt)).scalars().all())

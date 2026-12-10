"""`ops_workspace_ai_overrides` (#716, ADR 0706): the platform AI override of one workspace.

A global table (no RLS). `current()` reads the row of the session's own tenant (`app.tenant_id`),
so a tenant session never sees another workspace's override; the `/ops/v1` side reads and writes
by an explicit workspace id.
"""

from __future__ import annotations

import uuid
from typing import Literal

from sqlalchemy import Uuid, cast, delete, func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core import clock
from app.core.ai_features import MASTER_KEY
from app.models.ops_ai_override import OpsWorkspaceAIOverride
from app.models.user import User

Override = OpsWorkspaceAIOverride


def off_of(row: Override | None) -> frozenset[str] | Literal["all"]:
    """What a row turns off: `"all"`, the feature keys, or nothing (no row)."""
    if row is None:
        return frozenset()
    if row.all_off:
        return MASTER_KEY
    return frozenset(row.features_off)


class OpsAIOverrideRepository:
    def __init__(self, db: AsyncSession) -> None:
        self.db = db

    async def current(self) -> Override | None:
        """The override of the session's tenant (none in a system session). One PK read."""
        tenant = cast(func.nullif(func.current_setting("app.tenant_id", True), ""), Uuid)
        stmt = select(Override).where(Override.workspace_id == tenant)
        return (await self.db.execute(stmt)).scalar_one_or_none()

    async def get(self, workspace_id: uuid.UUID, *, lock: bool = False) -> Override | None:
        stmt = select(Override).where(Override.workspace_id == workspace_id)
        if lock:
            stmt = stmt.with_for_update()
        return (await self.db.execute(stmt)).scalar_one_or_none()

    async def with_setter_email(
        self, workspace_id: uuid.UUID
    ) -> tuple[Override, str | None] | None:
        """The row and the email of the operator who set it (one query)."""
        stmt = (
            select(Override, User.email)
            .outerjoin(User, User.id == Override.set_by)
            .where(Override.workspace_id == workspace_id)
        )
        found = (await self.db.execute(stmt)).one_or_none()
        return (found[0], found[1]) if found is not None else None

    async def upsert(
        self,
        workspace_id: uuid.UUID,
        *,
        all_off: bool,
        features_off: list[str],
        reason: str,
        set_by: uuid.UUID | None,
    ) -> Override:
        row = await self.get(workspace_id, lock=True)
        if row is None:
            row = Override(workspace_id=workspace_id)
            self.db.add(row)
        row.all_off = all_off
        row.features_off = features_off
        row.reason = reason
        row.set_by = set_by
        row.set_at = clock.now()
        await self.db.flush()
        await self.db.refresh(row)
        return row

    async def delete(self, workspace_id: uuid.UUID) -> None:
        await self.db.execute(delete(Override).where(Override.workspace_id == workspace_id))

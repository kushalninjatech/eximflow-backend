"""`platform_settings` (#741, ADR 0760; #713 adds its key): one JSON value per key, global (no
RLS). No row = the caller's code default."""

from __future__ import annotations

import uuid
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.logging import get_logger
from app.models.platform_settings import PlatformSetting

log = get_logger("platform_settings")


class PlatformSettingsRepository:
    def __init__(self, session: AsyncSession) -> None:
        self.db = session

    async def get(self, key: str) -> PlatformSetting | None:
        stmt = select(PlatformSetting).where(PlatformSetting.key == key)
        return (await self.db.execute(stmt)).scalar_one_or_none()

    async def get_json(self, key: str) -> dict[str, Any] | None:
        """The stored object; None without a row (or, logged, when the value isn't an object)."""
        row = await self.get(key)
        if row is None:
            return None
        if not isinstance(row.value, dict):
            log.warning("platform_setting_not_an_object", key=key)
            return None
        return row.value

    async def get_bool(self, key: str, default: bool) -> bool:
        """A switch stored as `{"value": true|false}` (#713); `default` without a valid row."""
        value = await self.get_json(key)
        found = value.get("value") if value is not None else None
        return found if isinstance(found, bool) else default

    async def set(
        self, key: str, value: dict[str, Any], user_id: uuid.UUID | None
    ) -> PlatformSetting:
        """Insert or replace the key's value (`updated_at = now()`)."""
        stmt = insert(PlatformSetting).values(key=key, value=value, updated_by=user_id)
        stmt = stmt.on_conflict_do_update(
            index_elements=[PlatformSetting.key],
            set_={"value": value, "updated_by": user_id, "updated_at": func.now()},
        )
        await self.db.execute(stmt)
        row = await self.get(key)
        assert row is not None  # just written
        await self.db.refresh(row)
        return row

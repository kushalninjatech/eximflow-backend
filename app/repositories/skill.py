"""Skills and their versions (ADR 0062). RLS scopes every query to the session's tenant."""

from __future__ import annotations

import builtins
import uuid

from sqlalchemy import func, select

from app.models.skill import Skill, SkillVersion
from app.repositories.base import BaseRepository


class SkillRepository(BaseRepository[Skill]):
    model = Skill

    async def by_name(self, name: str) -> Skill | None:
        stmt = select(Skill).where(func.lower(Skill.name) == name.strip().lower())
        return (await self.db.execute(stmt)).scalars().first()

    async def all(self) -> builtins.list[Skill]:
        stmt = select(Skill).order_by(Skill.name, Skill.id)
        return list((await self.db.execute(stmt)).scalars())


class SkillVersionRepository(BaseRepository[SkillVersion]):
    model = SkillVersion

    async def for_skill(self, skill_id: uuid.UUID) -> builtins.list[SkillVersion]:
        stmt = (
            select(SkillVersion)
            .where(SkillVersion.skill_id == skill_id)
            .order_by(SkillVersion.version_no)
        )
        return list((await self.db.execute(stmt)).scalars())

    async def get_for_skill(
        self, skill_id: uuid.UUID, version_no: int, *, lock: bool = False
    ) -> SkillVersion | None:
        stmt = select(SkillVersion).where(
            SkillVersion.skill_id == skill_id, SkillVersion.version_no == version_no
        )
        if lock:
            stmt = stmt.with_for_update()
        return (await self.db.execute(stmt)).scalars().first()

    async def next_version_no(self, skill_id: uuid.UUID) -> int:
        stmt = select(func.coalesce(func.max(SkillVersion.version_no), 0)).where(
            SkillVersion.skill_id == skill_id
        )
        return int((await self.db.execute(stmt)).scalar_one()) + 1

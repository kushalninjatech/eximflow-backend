"""Rule packs, their versions, rules, dependencies and rule suggestions (tenant-scoped)."""

from __future__ import annotations

import uuid
from collections.abc import Sequence

from sqlalchemy import delete, func, select

from app.models.rule_pack import (
    DocRequirementRule,
    DocumentDependency,
    RulePack,
    RulePackVersion,
    RuleSuggestion,
)
from app.repositories.base import BaseRepository


class RulePackRepository(BaseRepository[RulePack]):
    model = RulePack

    async def get_live(self, pack_id: uuid.UUID, *, lock: bool = False) -> RulePack | None:
        stmt = select(RulePack).where(RulePack.id == pack_id, RulePack.archived_at.is_(None))
        if lock:
            stmt = stmt.with_for_update()
        return (await self.db.execute(stmt)).scalar_one_or_none()

    async def get_by_code(self, code: str) -> RulePack | None:
        stmt = select(RulePack).where(RulePack.code == code, RulePack.archived_at.is_(None))
        return (await self.db.execute(stmt)).scalar_one_or_none()

    async def count_live(self) -> int:
        stmt = select(func.count()).select_from(RulePack).where(RulePack.archived_at.is_(None))
        return int((await self.db.execute(stmt)).scalar_one())

    async def search(
        self,
        *,
        status: str | None,
        jurisdiction: str | None,
        cursor: str | None,
        limit: int | None,
    ) -> tuple[list[RulePack], str | None]:
        stmt = select(RulePack).where(RulePack.archived_at.is_(None))
        if status:
            stmt = stmt.where(RulePack.status == status)
        if jurisdiction:
            stmt = stmt.where(RulePack.jurisdiction == jurisdiction)
        return await self.page(stmt, sort=[RulePack.code, RulePack.id], cursor=cursor, limit=limit)

    async def active_published(self) -> list[RulePack]:
        stmt = (
            select(RulePack)
            .where(
                RulePack.archived_at.is_(None),
                RulePack.status == "active",
                RulePack.published_version_no.is_not(None),
            )
            .order_by(RulePack.code, RulePack.id)
        )
        return list((await self.db.execute(stmt)).scalars())


class RulePackVersionRepository(BaseRepository[RulePackVersion]):
    model = RulePackVersion

    async def for_pack(self, pack_id: uuid.UUID) -> list[RulePackVersion]:
        stmt = (
            select(RulePackVersion)
            .where(RulePackVersion.rule_pack_id == pack_id)
            .order_by(RulePackVersion.version_no)
        )
        return list((await self.db.execute(stmt)).scalars())

    async def get_no(self, pack_id: uuid.UUID, version_no: int) -> RulePackVersion | None:
        stmt = select(RulePackVersion).where(
            RulePackVersion.rule_pack_id == pack_id, RulePackVersion.version_no == version_no
        )
        return (await self.db.execute(stmt)).scalar_one_or_none()

    async def draft(self, pack_id: uuid.UUID) -> RulePackVersion | None:
        stmt = select(RulePackVersion).where(
            RulePackVersion.rule_pack_id == pack_id, RulePackVersion.status == "draft"
        )
        return (await self.db.execute(stmt)).scalar_one_or_none()

    async def latest_no(self, pack_id: uuid.UUID) -> int:
        stmt = select(func.max(RulePackVersion.version_no)).where(
            RulePackVersion.rule_pack_id == pack_id
        )
        return int((await self.db.execute(stmt)).scalar_one() or 0)


class DocRequirementRuleRepository(BaseRepository[DocRequirementRule]):
    model = DocRequirementRule

    async def for_versions(self, version_ids: Sequence[uuid.UUID]) -> list[DocRequirementRule]:
        if not version_ids:
            return []
        stmt = (
            select(DocRequirementRule)
            .where(DocRequirementRule.rule_pack_version_id.in_(version_ids))
            .order_by(DocRequirementRule.position, DocRequirementRule.rule_key)
        )
        return list((await self.db.execute(stmt)).scalars())

    async def replace_for_version(
        self, version_id: uuid.UUID, rules: Sequence[DocRequirementRule]
    ) -> None:
        await self.db.execute(
            delete(DocRequirementRule).where(DocRequirementRule.rule_pack_version_id == version_id)
        )
        self.db.add_all(rules)
        await self.db.flush()


class DocumentDependencyRepository(BaseRepository[DocumentDependency]):
    model = DocumentDependency

    async def for_versions(self, version_ids: Sequence[uuid.UUID]) -> list[DocumentDependency]:
        if not version_ids:
            return []
        stmt = (
            select(DocumentDependency)
            .where(DocumentDependency.rule_pack_version_id.in_(version_ids))
            .order_by(
                DocumentDependency.document_type_code, DocumentDependency.depends_on_type_code
            )
        )
        return list((await self.db.execute(stmt)).scalars())

    async def replace_for_version(
        self, version_id: uuid.UUID, dependencies: Sequence[DocumentDependency]
    ) -> None:
        await self.db.execute(
            delete(DocumentDependency).where(DocumentDependency.rule_pack_version_id == version_id)
        )
        self.db.add_all(dependencies)
        await self.db.flush()


class RuleSuggestionRepository(BaseRepository[RuleSuggestion]):
    model = RuleSuggestion

    async def search(
        self, *, status: str | None, cursor: str | None, limit: int | None
    ) -> tuple[list[RuleSuggestion], str | None]:
        stmt = select(RuleSuggestion)
        if status:
            stmt = stmt.where(RuleSuggestion.status == status)
        return await self.page(
            stmt,
            sort=[RuleSuggestion.created_at, RuleSuggestion.id],
            cursor=cursor,
            limit=limit,
            descending=True,
        )

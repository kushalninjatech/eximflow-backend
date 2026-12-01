"""Follow-ups data access (tenant-scoped, RLS)."""

from __future__ import annotations

import builtins
import uuid
from collections.abc import Sequence
from dataclasses import dataclass

from sqlalchemy import func, select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.follow_up import FollowUp, FollowUpStepRecord
from app.models.intake import Commitment
from app.repositories.activity import AuditRepository, EventRepository
from app.repositories.approval import ApprovalRepositories
from app.repositories.base import BaseRepository
from app.repositories.compose import ComposeLookupRepository
from app.repositories.identity import TenantRepository
from app.repositories.party import ContactRepository
from app.repositories.reliability import TimerRepository
from app.repositories.rule_pack import (
    DocRequirementRuleRepository,
    DocumentDependencyRepository,
    RulePackRepository,
    RulePackVersionRepository,
    RuleSuggestionRepository,
)
from app.repositories.shipment import ShipmentRepositories


class FollowUpRepository(BaseRepository[FollowUp]):
    model = FollowUp

    async def commitment_status(self, commitment_id: uuid.UUID) -> str | None:
        """The Smart inbox commitment a COMMITMENT follow-up chases (ADR 0063)."""
        stmt = select(Commitment.status).where(Commitment.id == commitment_id)
        return (await self.db.execute(stmt)).scalar_one_or_none()

    async def get_locked(self, follow_up_id: uuid.UUID) -> FollowUp | None:
        stmt = select(FollowUp).where(FollowUp.id == follow_up_id).with_for_update()
        return (await self.db.execute(stmt)).scalar_one_or_none()

    async def by_dedupe_key(self, key: str, *, lock: bool = False) -> FollowUp | None:
        stmt = select(FollowUp).where(FollowUp.dedupe_key == key)
        if lock:
            stmt = stmt.with_for_update()
        return (await self.db.execute(stmt)).scalar_one_or_none()

    async def insert_if_absent(self, row: FollowUp) -> FollowUp:
        """Create the chase once per dedupe key (concurrent triggers find the same row)."""
        values = {
            c.key: getattr(row, c.key)
            for c in FollowUp.__table__.columns
            if getattr(row, c.key, None) is not None
        }
        await self.db.execute(
            insert(FollowUp)
            .values(**values)
            .on_conflict_do_nothing(index_elements=["tenant_id", "dedupe_key"])
        )
        found = await self.by_dedupe_key(row.dedupe_key, lock=True)
        assert found is not None
        return found

    async def open_for_shipment(self, shipment_id: uuid.UUID) -> builtins.list[FollowUp]:
        stmt = (
            select(FollowUp)
            .where(FollowUp.shipment_id == shipment_id, FollowUp.status.in_(["open", "snoozed"]))
            .order_by(FollowUp.created_at, FollowUp.id)
        )
        return list((await self.db.execute(stmt)).scalars())

    async def search(
        self,
        *,
        statuses: Sequence[str],
        shipment_id: uuid.UUID | None,
        kind: str | None,
        cursor: str | None,
        limit: int | None,
    ) -> tuple[builtins.list[FollowUp], str | None]:
        stmt = select(FollowUp)
        if statuses:
            stmt = stmt.where(FollowUp.status.in_(list(statuses)))
        if shipment_id is not None:
            stmt = stmt.where(FollowUp.shipment_id == shipment_id)
        if kind:
            stmt = stmt.where(FollowUp.kind == kind)
        return await self.page(
            stmt,
            sort=[FollowUp.created_at, FollowUp.id],
            cursor=cursor,
            limit=limit,
            descending=True,
        )


class FollowUpStepRepository(BaseRepository[FollowUpStepRecord]):
    model = FollowUpStepRecord

    async def for_follow_up(self, follow_up_id: uuid.UUID) -> builtins.list[FollowUpStepRecord]:
        stmt = (
            select(FollowUpStepRecord)
            .where(FollowUpStepRecord.follow_up_id == follow_up_id)
            .order_by(FollowUpStepRecord.step_no)
        )
        return list((await self.db.execute(stmt)).scalars())

    async def next_no(self, follow_up_id: uuid.UUID) -> int:
        stmt = select(func.coalesce(func.max(FollowUpStepRecord.step_no), 0)).where(
            FollowUpStepRecord.follow_up_id == follow_up_id
        )
        return int((await self.db.execute(stmt)).scalar_one()) + 1


@dataclass(frozen=True)
class FollowUpRepositories:
    follow_ups: FollowUpRepository
    steps: FollowUpStepRepository
    shipments: ShipmentRepositories
    contacts: ContactRepository
    lookups: ComposeLookupRepository
    approvals: ApprovalRepositories
    timers: TimerRepository
    tenants: TenantRepository
    audit: AuditRepository
    events: EventRepository
    rule_packs: RulePackRepository
    rule_pack_versions: RulePackVersionRepository
    rules: DocRequirementRuleRepository
    dependencies: DocumentDependencyRepository
    suggestions: RuleSuggestionRepository

    @classmethod
    def on(cls, db: AsyncSession) -> FollowUpRepositories:
        return cls(
            rule_packs=RulePackRepository(db),
            rule_pack_versions=RulePackVersionRepository(db),
            rules=DocRequirementRuleRepository(db),
            dependencies=DocumentDependencyRepository(db),
            suggestions=RuleSuggestionRepository(db),
            follow_ups=FollowUpRepository(db),
            steps=FollowUpStepRepository(db),
            shipments=ShipmentRepositories.from_session(db),
            contacts=ContactRepository(db),
            lookups=ComposeLookupRepository(db),
            approvals=ApprovalRepositories.on(db),
            timers=TimerRepository(db),
            tenants=TenantRepository(db),
            audit=AuditRepository(db),
            events=EventRepository(db),
        )

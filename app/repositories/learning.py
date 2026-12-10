"""Read side of learning from feedback (BUILD_PROMPT §11.3, ADR 0061). RLS-scoped reads only."""

from __future__ import annotations

import builtins
import uuid
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from dataclasses import dataclass
from datetime import datetime
from typing import Any

from sqlalchemy import and_, select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.core.approval_constants import FeedbackKind
from app.core.document_constants import FieldFeedbackKind
from app.core.rules_constants import DiscrepancyStatus
from app.core.tenancy import TenantContext
from app.db.session import system_session, tenant_session
from app.models.approval import Approval, Feedback
from app.models.check import Discrepancy
from app.models.document import Document, FieldCorrection
from app.models.rule_pack import RuleSuggestion
from app.models.shipment import Shipment
from app.models.tenant import Tenant
from app.repositories.purser import PurserStoreRepositories
from app.repositories.rule_pack import (
    DocRequirementRuleRepository,
    DocumentDependencyRepository,
    RulePackRepository,
    RulePackVersionRepository,
    RuleSuggestionRepository,
)

MAX_ROWS = 5000


@dataclass(frozen=True)
class ApprovalEdit:
    feedback_id: uuid.UUID
    approval_id: uuid.UUID
    party_id: uuid.UUID | None
    action_type: str
    diff: dict[str, Any]
    at: datetime


@dataclass(frozen=True)
class FieldFix:
    correction_id: uuid.UUID
    document_id: uuid.UUID
    document_type: str
    party_id: uuid.UUID
    field_key: str
    before: str | None
    after: str | None
    at: datetime


@dataclass(frozen=True)
class DiscrepancyFix:
    discrepancy_id: uuid.UUID
    shipment_id: uuid.UUID
    destination_country: str
    rule_key: str
    rule_name: str
    field_key: str
    subject_source: str | None
    at: datetime


class LearningRepository:
    def __init__(self, db: AsyncSession) -> None:
        self.db = db

    async def approval_edits(self, *, since: datetime) -> builtins.list[ApprovalEdit]:
        stmt = (
            select(Feedback, Approval)
            .join(
                Approval,
                and_(Feedback.subject_type == "approval", Feedback.subject_id == Approval.id),
            )
            .where(
                Feedback.kind == FeedbackKind.EDIT.value,
                Feedback.diff.is_not(None),
                Feedback.created_at >= since,
            )
            .order_by(Feedback.created_at, Feedback.id)
            .limit(MAX_ROWS)
            # Learning reads every entity's edits; it returns no approval to a person (#631).
            .execution_options(entity_scope=False)
        )
        return [
            ApprovalEdit(
                feedback_id=f.id,
                approval_id=a.id,
                party_id=a.recipient_party_id,
                action_type=a.action_type,
                diff=dict(f.diff or {}),
                at=f.created_at,
            )
            for f, a in (await self.db.execute(stmt)).all()
        ]

    async def field_fixes(self, *, since: datetime) -> builtins.list[FieldFix]:
        stmt = (
            select(FieldCorrection, Document, Shipment)
            .join(Document, Document.id == FieldCorrection.document_id)
            .join(Shipment, Shipment.id == Document.shipment_id)
            .where(
                FieldCorrection.kind == FieldFeedbackKind.CORRECT.value,
                FieldCorrection.created_at >= since,
            )
            .order_by(FieldCorrection.created_at, FieldCorrection.id)
            .limit(MAX_ROWS)
        )
        return [
            FieldFix(
                correction_id=c.id,
                document_id=d.id,
                document_type=d.document_type_code,
                party_id=s.customer_id,
                field_key=c.field_key,
                before=c.previous_value,
                after=c.new_value,
                at=c.created_at,
            )
            for c, d, s in (await self.db.execute(stmt)).all()
        ]

    async def discrepancy_fixes(self, *, since: datetime) -> builtins.list[DiscrepancyFix]:
        stmt = (
            select(Discrepancy, Shipment)
            .join(Shipment, Shipment.id == Discrepancy.shipment_id)
            .where(
                Discrepancy.status == DiscrepancyStatus.FIXED.value,
                Discrepancy.created_at >= since,
            )
            .order_by(Discrepancy.created_at, Discrepancy.id)
            .limit(MAX_ROWS)
        )
        return [
            DiscrepancyFix(
                discrepancy_id=d.id,
                shipment_id=s.id,
                destination_country=s.destination_country,
                rule_key=d.rule_key,
                rule_name=d.rule_name,
                field_key=d.field_key,
                subject_source=d.subject_source,
                at=d.resolved_at or d.updated_at,
            )
            for d, s in (await self.db.execute(stmt)).all()
        ]

    async def rule_suggestion_exists(self, rule_key: str) -> bool:
        stmt = select(RuleSuggestion.id).where(
            RuleSuggestion.proposed_rule["rule_key"].astext == rule_key
        )
        return (await self.db.execute(stmt)).first() is not None


async def active_tenant_ids(db: AsyncSession) -> builtins.list[uuid.UUID]:
    """Tenant ids only (global table, no tenant rows): the nightly jobs fan out per tenant."""
    stmt = select(Tenant.id).where(Tenant.status == "active").order_by(Tenant.id)
    return list((await db.execute(stmt)).scalars())


@dataclass(frozen=True)
class MemoryJobRepositories:
    """What the nightly memory job touches, on one tenant session."""

    learning: LearningRepository
    store: PurserStoreRepositories
    rule_packs: RulePackRepository
    rule_pack_versions: RulePackVersionRepository
    doc_rules: DocRequirementRuleRepository
    doc_dependencies: DocumentDependencyRepository
    rule_suggestions: RuleSuggestionRepository


@asynccontextmanager
async def memory_job_repositories(
    ctx: TenantContext, factory: async_sessionmaker[AsyncSession]
) -> AsyncIterator[MemoryJobRepositories]:
    async with tenant_session(ctx, factory) as session:
        yield MemoryJobRepositories(
            learning=LearningRepository(session),
            store=PurserStoreRepositories.on(session),
            rule_packs=RulePackRepository(session),
            rule_pack_versions=RulePackVersionRepository(session),
            doc_rules=DocRequirementRuleRepository(session),
            doc_dependencies=DocumentDependencyRepository(session),
            rule_suggestions=RuleSuggestionRepository(session),
        )


async def tenants_for_memory_jobs(
    factory: async_sessionmaker[AsyncSession],
) -> builtins.list[uuid.UUID]:
    async with system_session(factory) as session:
        return await active_tenant_ids(session)

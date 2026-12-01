"""Approvals, autonomy policies and feedback data access (tenant-scoped, RLS)."""

from __future__ import annotations

import uuid
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from dataclasses import dataclass
from datetime import datetime, timedelta

from sqlalchemy import ColumnElement, Select, and_, case, func, select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.core.approval_constants import ACTIONS, ApprovalStatus, ApprovalTab, AutonomyLevel
from app.core.ids import new_id
from app.core.tenancy import TenantContext
from app.db.session import SessionFactory, tenant_session
from app.models.approval import Approval, AutonomyPolicy, Feedback
from app.models.party import Contact, Party
from app.repositories.activity import AuditRepository, EventRepository
from app.repositories.base import BaseRepository
from app.repositories.identity import TenantRepository
from app.repositories.membership import MembershipRepository
from app.repositories.party import ContactRepository, PartyRepository
from app.repositories.reliability import OutboxRepository, TimerRepository

DECISION_ACTIONS = sorted(t.value for t, spec in ACTIONS.items() if spec.is_decision)
DEADLINE_RISK_WINDOW = timedelta(hours=24)


def _tab_filter(tab: ApprovalTab, now: datetime) -> ColumnElement[bool] | None:
    match tab:
        case ApprovalTab.DEADLINE_RISK:
            return and_(
                Approval.expires_at.is_not(None),
                Approval.expires_at <= now + DEADLINE_RISK_WINDOW,
            )
        case ApprovalTab.MONEY:
            return Approval.money_amount.is_not(None)
        case ApprovalTab.DECISIONS:
            return Approval.action_type.in_(DECISION_ACTIONS)
        case _:
            return None


@dataclass(frozen=True)
class AutomationCounts:
    automation: str
    today: int
    pending: int
    decided: int
    approved_as_is: int
    edited: int
    rejected: int
    automatic: int


class ApprovalRepository(BaseRepository[Approval]):
    model = Approval

    async def by_dedupe_key(self, key: str) -> Approval | None:
        stmt = select(Approval).where(Approval.dedupe_key == key)
        return (await self.db.execute(stmt)).scalar_one_or_none()

    async def get_locked(self, approval_id: uuid.UUID) -> Approval | None:
        stmt = select(Approval).where(Approval.id == approval_id).with_for_update()
        return (await self.db.execute(stmt)).scalar_one_or_none()

    async def pending_for_subject(self, subject_type: str, subject_id: uuid.UUID) -> list[Approval]:
        stmt = (
            select(Approval)
            .where(
                Approval.subject_type == subject_type,
                Approval.subject_id == subject_id,
                Approval.status == "pending",
            )
            .with_for_update()
        )
        return list((await self.db.execute(stmt)).scalars())

    async def by_outbox_item(self, outbox_item_id: uuid.UUID) -> Approval | None:
        stmt = select(Approval).where(Approval.outbox_item_id == outbox_item_id).with_for_update()
        return (await self.db.execute(stmt)).scalar_one_or_none()

    def _filtered(
        self, *, status: str | None, automation: str | None, tab: ApprovalTab, now: datetime
    ) -> Select[Approval]:
        stmt = select(Approval)
        if status:
            stmt = stmt.where(Approval.status == status)
        if automation:
            stmt = stmt.where(Approval.automation == automation)
        condition = _tab_filter(tab, now)
        if condition is not None:
            stmt = stmt.where(condition)
        return stmt

    async def search(
        self,
        *,
        status: str | None,
        automation: str | None,
        tab: ApprovalTab,
        now: datetime,
        cursor: str | None,
        limit: int | None,
    ) -> tuple[list[Approval], str | None]:
        stmt = self._filtered(status=status, automation=automation, tab=tab, now=now)
        return await self.page(
            stmt,
            sort=[Approval.created_at, Approval.id],
            cursor=cursor,
            limit=limit,
            descending=True,
        )

    async def tab_counts(
        self, *, status: str | None, automation: str | None, now: datetime
    ) -> dict[ApprovalTab, int]:
        base = self._filtered(status=status, automation=automation, tab=ApprovalTab.ALL, now=now)
        columns = [func.count(Approval.id)]
        for tab in (ApprovalTab.DEADLINE_RISK, ApprovalTab.MONEY, ApprovalTab.DECISIONS):
            condition = _tab_filter(tab, now)
            assert condition is not None
            columns.append(func.count(case((condition, 1))))
        row = (await self.db.execute(base.with_only_columns(*columns))).one()
        return {
            ApprovalTab.ALL: int(row[0]),
            ApprovalTab.DEADLINE_RISK: int(row[1]),
            ApprovalTab.MONEY: int(row[2]),
            ApprovalTab.DECISIONS: int(row[3]),
        }

    async def automation_counts(
        self, *, today_from: datetime, window_from: datetime
    ) -> dict[str, AutomationCounts]:
        """Per automation: proposals today, pending now, and human decisions in the window."""
        human = Approval.decided_by.is_not(None)
        in_window = Approval.decided_at >= window_from

        def count_where(*conditions: ColumnElement[bool]) -> ColumnElement[int]:
            return func.count(case((and_(*conditions), 1)))

        stmt = select(
            Approval.automation,
            count_where(Approval.created_at >= today_from),
            count_where(Approval.status == ApprovalStatus.PENDING.value),
            count_where(human, in_window),
            count_where(human, in_window, Approval.status == ApprovalStatus.APPROVED.value),
            count_where(
                human, in_window, Approval.status == ApprovalStatus.EDITED_AND_APPROVED.value
            ),
            count_where(human, in_window, Approval.status == ApprovalStatus.REJECTED.value),
            count_where(
                Approval.autonomy_policy_id.is_not(None), Approval.created_at >= window_from
            ),
        ).group_by(Approval.automation)
        out: dict[str, AutomationCounts] = {}
        for row in (await self.db.execute(stmt)).all():
            out[row[0]] = AutomationCounts(row[0], *(int(v) for v in row[1:]))
        return out

    async def recipient_names(
        self, party_ids: set[uuid.UUID], contact_ids: set[uuid.UUID]
    ) -> tuple[dict[uuid.UUID, str], dict[uuid.UUID, str]]:
        """Display names for approval recipients (soft-deleted ones included: history)."""
        parties: dict[uuid.UUID, str] = {}
        contacts: dict[uuid.UUID, str] = {}
        if party_ids:
            stmt = select(Party.id, Party.display_name, Party.legal_name).where(
                Party.id.in_(party_ids)
            )
            for pid, display, legal in (await self.db.execute(stmt)).all():
                parties[pid] = display or legal
        if contact_ids:
            cstmt = select(Contact.id, Contact.name).where(Contact.id.in_(contact_ids))
            for cid, name in (await self.db.execute(cstmt)).all():
                contacts[cid] = name
        return parties, contacts


class AutonomyPolicyRepository(BaseRepository[AutonomyPolicy]):
    model = AutonomyPolicy

    async def get_exact(
        self, automation: str, action_type: str, recipient_class: str, *, lock: bool = False
    ) -> AutonomyPolicy | None:
        stmt = select(AutonomyPolicy).where(
            AutonomyPolicy.automation == automation,
            AutonomyPolicy.action_type == action_type,
            AutonomyPolicy.recipient_class == recipient_class,
        )
        if lock:
            stmt = stmt.with_for_update()
        return (await self.db.execute(stmt)).scalar_one_or_none()

    async def get_or_create_locked(
        self,
        *,
        tenant_id: uuid.UUID,
        automation: str,
        action_type: str,
        recipient_class: str,
        actor_id: uuid.UUID | None,
    ) -> AutonomyPolicy:
        """The policy row for this exact key, locked; created at always_ask when missing."""
        await self.db.execute(
            insert(AutonomyPolicy)
            .values(
                id=new_id(),
                tenant_id=tenant_id,
                automation=automation,
                action_type=action_type,
                recipient_class=recipient_class,
                level=AutonomyLevel.ALWAYS_ASK.value,
                conditions={},
                consecutive_approved_as_is=0,
                approved_as_is_total=0,
                edited_total=0,
                rejected_total=0,
                version=1,
                created_by=actor_id,
                updated_by=actor_id,
            )
            .on_conflict_do_nothing(
                index_elements=["tenant_id", "automation", "action_type", "recipient_class"]
            )
        )
        policy = await self.get_exact(automation, action_type, recipient_class, lock=True)
        assert policy is not None
        return policy

    async def all(self) -> list[AutonomyPolicy]:
        stmt = select(AutonomyPolicy).order_by(
            AutonomyPolicy.automation,
            AutonomyPolicy.action_type,
            AutonomyPolicy.recipient_class,
        )
        return list((await self.db.execute(stmt)).scalars())


class FeedbackRepository(BaseRepository[Feedback]):
    model = Feedback

    async def for_subject(self, subject_type: str, subject_id: uuid.UUID) -> list[Feedback]:
        stmt = (
            select(Feedback)
            .where(Feedback.subject_type == subject_type, Feedback.subject_id == subject_id)
            .order_by(Feedback.created_at, Feedback.id)
        )
        return list((await self.db.execute(stmt)).scalars())


@dataclass(frozen=True)
class ApprovalRepositories:
    """Everything the approval and outbox services touch, on one tenant session."""

    approvals: ApprovalRepository
    policies: AutonomyPolicyRepository
    feedback: FeedbackRepository
    outbox: OutboxRepository
    timers: TimerRepository
    parties: PartyRepository
    contacts: ContactRepository
    memberships: MembershipRepository
    tenants: TenantRepository
    audit: AuditRepository
    events: EventRepository
    # The tenant session itself, for handlers that need other modules' repositories in the same
    # transaction (outbox action handlers, approval guards).
    session: AsyncSession

    @classmethod
    def on(cls, session: AsyncSession) -> ApprovalRepositories:
        return cls(
            session=session,
            approvals=ApprovalRepository(session),
            policies=AutonomyPolicyRepository(session),
            feedback=FeedbackRepository(session),
            outbox=OutboxRepository(session),
            timers=TimerRepository(session),
            parties=PartyRepository(session),
            contacts=ContactRepository(session),
            memberships=MembershipRepository(session),
            tenants=TenantRepository(session),
            audit=AuditRepository(session),
            events=EventRepository(session),
        )


@asynccontextmanager
async def approval_repositories(
    ctx: TenantContext, factory: async_sessionmaker[AsyncSession] = SessionFactory
) -> AsyncIterator[ApprovalRepositories]:
    """One tenant transaction with every approval/outbox repository (commits on exit)."""
    async with tenant_session(ctx, factory) as session:
        yield ApprovalRepositories.on(session)

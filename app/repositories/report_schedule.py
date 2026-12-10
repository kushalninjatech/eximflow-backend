"""Report schedules (ADR 0393). Tenant-scoped through RLS; every member who reads trade records
sees the workspace's schedules."""

from __future__ import annotations

import builtins
import uuid
from collections.abc import Sequence
from dataclasses import dataclass

from sqlalchemy import func, select, tuple_
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.constants import MembershipStatus
from app.core.exceptions import BadRequestError
from app.core.pagination import clamp_limit, decode_cursor, encode_cursor
from app.models.approval import Approval
from app.models.dashboard import Dashboard
from app.models.membership import Membership
from app.models.report_schedule import ReportSchedule
from app.models.user import User


@dataclass(frozen=True, slots=True)
class MemberContact:
    """An active member of this workspace, as a schedule recipient (from master data)."""

    user_id: uuid.UUID
    email: str
    name: str


class ReportScheduleRepository:
    def __init__(self, db: AsyncSession) -> None:
        self.db = db

    async def add(self, schedule: ReportSchedule) -> ReportSchedule:
        self.db.add(schedule)
        await self.db.flush()
        return schedule

    async def flush(self) -> None:
        await self.db.flush()

    async def refresh(self, schedule: ReportSchedule) -> None:
        await self.db.refresh(schedule)

    async def get(self, schedule_id: uuid.UUID, *, lock: bool = False) -> ReportSchedule | None:
        """A schedule of this workspace, archived or not."""
        stmt = select(ReportSchedule).where(ReportSchedule.id == schedule_id)
        if lock:
            stmt = stmt.with_for_update()
        return (await self.db.execute(stmt)).scalar_one_or_none()

    async def search(
        self,
        *,
        report_key: str | None,
        dashboard_id: uuid.UUID | None,
        status: str | None,
        include_archived: bool,
        cursor: str | None,
        limit: int | None,
    ) -> tuple[builtins.list[ReportSchedule], str | None]:
        """By `(lower(name), id)`, keyset-paged."""
        folded = func.lower(ReportSchedule.name)
        stmt = select(ReportSchedule, folded.label("folded"))
        if report_key is not None:
            stmt = stmt.where(
                ReportSchedule.target["kind"].astext == "report",
                ReportSchedule.target["report_key"].astext == report_key,
            )
        if dashboard_id is not None:
            stmt = stmt.where(
                ReportSchedule.target["kind"].astext == "dashboard",
                ReportSchedule.target["dashboard_id"].astext == str(dashboard_id),
            )
        if status is not None:
            stmt = stmt.where(ReportSchedule.status == status)
        if not include_archived:
            stmt = stmt.where(ReportSchedule.archived_at.is_(None))
        if cursor is not None:
            after = decode_cursor(cursor, arity=2)
            if not isinstance(after[0], str) or not isinstance(after[1], uuid.UUID):
                raise BadRequestError("This page link is no longer valid. Reload the list.")
            stmt = stmt.where(tuple_(folded, ReportSchedule.id) > tuple_(*after))
        size = clamp_limit(limit)
        rows = list(
            (await self.db.execute(stmt.order_by(folded, ReportSchedule.id).limit(size + 1))).all()
        )
        page = [row[0] for row in rows[:size]]
        if len(rows) <= size:
            return page, None
        return page, encode_cursor((rows[size - 1][1], rows[size - 1][0].id))

    # ---------------------------------------------------------------- members (master data)

    async def active_members_by_ids(
        self, user_ids: Sequence[uuid.UUID]
    ) -> dict[uuid.UUID, MemberContact]:
        if not user_ids:
            return {}
        stmt = (
            select(User.id, User.email, User.full_name)
            .join(Membership, Membership.user_id == User.id)
            .where(
                User.id.in_(list(user_ids)),
                User.is_active.is_(True),
                Membership.status == MembershipStatus.ACTIVE.value,
            )
        )
        return {r[0]: MemberContact(r[0], r[1], r[2]) for r in (await self.db.execute(stmt)).all()}

    async def active_members_by_emails(self, emails: Sequence[str]) -> dict[str, MemberContact]:
        """Keyed by lower-cased address (users' emails are stored lower-cased)."""
        if not emails:
            return {}
        stmt = (
            select(User.id, User.email, User.full_name)
            .join(Membership, Membership.user_id == User.id)
            .where(
                User.email.in_([e.lower() for e in emails]),
                User.is_active.is_(True),
                Membership.status == MembershipStatus.ACTIVE.value,
            )
        )
        return {
            r[1].lower(): MemberContact(r[0], r[1], r[2])
            for r in (await self.db.execute(stmt)).all()
        }

    async def live_dashboard_exists(self, dashboard_id: uuid.UUID) -> bool:
        """Whoever's it is: a live dashboard of this workspace with this id."""
        stmt = select(Dashboard.id).where(
            Dashboard.id == dashboard_id, Dashboard.archived_at.is_(None)
        )
        return (await self.db.execute(stmt)).scalar_one_or_none() is not None

    async def user_timezone(self, user_id: uuid.UUID) -> str | None:
        """The member's own time zone from their profile (`users.timezone`)."""
        stmt = select(User.timezone).where(User.id == user_id)
        return (await self.db.execute(stmt)).scalar_one_or_none()

    async def rejection_reasons(
        self, approval_ids: Sequence[uuid.UUID]
    ) -> dict[uuid.UUID, str | None]:
        """Why a person rejected these approvals (one statement for a page of schedules)."""
        if not approval_ids:
            return {}
        stmt = select(Approval.id, Approval.reject_reason).where(
            Approval.id.in_(list(approval_ids))
        )
        return {r[0]: r[1] for r in (await self.db.execute(stmt)).all()}

    # --- #890 member email attachments
    async def schedule_for_run(self, run_id: uuid.UUID) -> ReportSchedule | None:
        """The schedule a run belongs to (archived or not), through the tenant's RLS session."""
        from app.models.report_schedule import ReportScheduleRun

        stmt = (
            select(ReportSchedule)
            .join(ReportScheduleRun, ReportScheduleRun.schedule_id == ReportSchedule.id)
            .where(ReportScheduleRun.id == run_id)
        )
        return (await self.db.execute(stmt)).scalar_one_or_none()

    # --- end #890

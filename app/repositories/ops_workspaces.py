"""Operator reads of workspaces (#715): the tenant list (system session) and per-workspace
member, last-active and usage reads (tenant session). Names, emails and counts only: never a
business record."""

from __future__ import annotations

import uuid
from datetime import datetime
from decimal import Decimal

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.ai_credits import CreditEntryKind, CreditRequestStatus
from app.core.constants import ActorType, MembershipStatus, TenantStatus
from app.core.platform_ops_constants import PLATFORM_TENANT_ID, PlatformHold
from app.models.ai_credits import AICreditAccount, AICreditEntry, AICreditRequest
from app.models.audit import AuditLog
from app.models.membership import Membership
from app.models.tenant import Tenant
from app.models.user import User


def _like_escape(text: str) -> str:
    return text.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")


class OpsWorkspaceRepository:
    def __init__(self, db: AsyncSession) -> None:
        self.db = db

    # ---------------------------------------------- system session

    async def tenants(
        self,
        *,
        q: str | None,
        hold: PlatformHold | None,
        no_hold: bool,
        include_deleted: bool,
        limit: int,
    ) -> list[Tenant]:
        """Newest first. `hold` filters to that hold, `no_hold` to workspaces with none."""
        stmt = select(Tenant).where(Tenant.is_platform.is_(False), Tenant.id != PLATFORM_TENANT_ID)
        if not include_deleted:
            stmt = stmt.where(Tenant.status != TenantStatus.DELETED.value)
        if q:
            pattern = f"%{_like_escape(q.lower())}%"
            stmt = stmt.where(
                func.lower(Tenant.name).like(pattern, escape="\\")
                | func.lower(Tenant.slug).like(pattern, escape="\\")
            )
        if hold is not None:
            stmt = stmt.where(Tenant.platform_hold == hold.value)
        elif no_hold:
            stmt = stmt.where(Tenant.platform_hold.is_(None))
        stmt = stmt.order_by(Tenant.created_at.desc(), Tenant.id.desc()).limit(limit)
        return list((await self.db.execute(stmt)).scalars())

    async def tenant(self, tenant_id: uuid.UUID) -> Tenant | None:
        return await self.db.get(Tenant, tenant_id)

    # ---------------------------------------------- tenant session

    async def active_member_count(self) -> int:
        stmt = select(func.count()).where(Membership.status == MembershipStatus.ACTIVE.value)
        return int(await self.db.scalar(stmt) or 0)

    async def credit_account(self) -> AICreditAccount | None:
        return (await self.db.execute(select(AICreditAccount).limit(1))).scalar_one_or_none()

    async def open_request_reference(self) -> str | None:
        stmt = (
            select(AICreditRequest.reference)
            .where(AICreditRequest.status == CreditRequestStatus.OPEN.value)
            .order_by(AICreditRequest.created_at.desc())
            .limit(1)
        )
        return await self.db.scalar(stmt)

    async def members(self) -> list[tuple[Membership, User]]:
        stmt = (
            select(Membership, User)
            .join(User, User.id == Membership.user_id)
            .order_by(Membership.created_at, Membership.id)
        )
        return [(m, u) for m, u in (await self.db.execute(stmt)).all()]

    async def last_active(self, since: datetime) -> dict[uuid.UUID, datetime]:
        """Latest human audit row per user since `since`."""
        stmt = (
            select(AuditLog.actor_id, func.max(AuditLog.created_at))
            .where(
                AuditLog.actor_type == ActorType.HUMAN.value,
                AuditLog.actor_id.is_not(None),
                AuditLog.created_at >= since,
            )
            .group_by(AuditLog.actor_id)
        )
        return {uid: at for uid, at in (await self.db.execute(stmt)).all() if uid is not None}

    async def credits_by_meter(self, start: datetime, end: datetime) -> dict[str, Decimal]:
        """Credits the ledger charged for usage in [start, end), per meter (positive)."""
        stmt = (
            select(AICreditEntry.meter, func.sum(-AICreditEntry.amount))
            .where(
                AICreditEntry.kind == CreditEntryKind.USAGE.value,
                AICreditEntry.meter.is_not(None),
                AICreditEntry.created_at >= start,
                AICreditEntry.created_at < end,
            )
            .group_by(AICreditEntry.meter)
        )
        return {m: Decimal(t) for m, t in (await self.db.execute(stmt)).all() if m is not None}

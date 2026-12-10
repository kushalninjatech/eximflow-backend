"""Operator-side reads and the request row of AI credits (#711, ADR 0702). The ledger itself
is `AICreditRepository` (#706); this adds the credit-request queries, the cycle's usage and the
whole rate card. Tenant tables need a tenant session; users and rates are global."""

from __future__ import annotations

import uuid
from datetime import datetime
from decimal import Decimal

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.ai_credits import CreditEntryKind
from app.models.ai_credits import AICreditAccount, AICreditEntry, AICreditRate, AICreditRequest
from app.models.user import User


class AICreditOpsRepository:
    def __init__(self, db: AsyncSession) -> None:
        self.db = db

    async def requests(self, status: str, *, limit: int) -> list[AICreditRequest]:
        """The workspace's requests with `status`: open oldest first, answered newest first."""
        stmt = select(AICreditRequest).where(AICreditRequest.status == status).limit(limit)
        if status == "open":
            stmt = stmt.order_by(AICreditRequest.created_at, AICreditRequest.id)
        else:
            stmt = stmt.order_by(
                AICreditRequest.resolved_at.desc(), AICreditRequest.created_at.desc()
            )
        return list((await self.db.execute(stmt)).scalars())

    async def request(self, request_id: uuid.UUID, *, lock: bool = False) -> AICreditRequest | None:
        stmt = select(AICreditRequest).where(AICreditRequest.id == request_id)
        if lock:
            stmt = stmt.with_for_update()
        return (await self.db.execute(stmt)).scalar_one_or_none()

    async def balance(self) -> Decimal | None:
        return await self.db.scalar(select(AICreditAccount.balance).limit(1))

    async def latest_entries(self, limit: int) -> list[AICreditEntry]:
        stmt = (
            select(AICreditEntry)
            .order_by(AICreditEntry.created_at.desc(), AICreditEntry.id.desc())
            .limit(limit)
        )
        return list((await self.db.execute(stmt)).scalars())

    async def used_since(self, since: datetime) -> Decimal:
        """Credits spent by usage since `since` (positive)."""
        total = await self.db.scalar(
            select(func.coalesce(func.sum(-AICreditEntry.amount), 0)).where(
                AICreditEntry.kind == CreditEntryKind.USAGE.value,
                AICreditEntry.created_at >= since,
            )
        )
        return Decimal(total or 0)

    async def emails(self, user_ids: list[uuid.UUID]) -> dict[uuid.UUID, str]:
        if not user_ids:
            return {}
        stmt = select(User.id, User.email).where(User.id.in_(user_ids))
        return {uid: email for uid, email in (await self.db.execute(stmt)).all()}

    async def all_rates(self) -> list[AICreditRate]:
        stmt = select(AICreditRate).order_by(AICreditRate.effective_from.desc(), AICreditRate.meter)
        return list((await self.db.execute(stmt)).scalars())

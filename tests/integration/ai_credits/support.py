"""Helpers for AI credits integration tests (ADR 0702): post credits, read the account, ledger,
audit rows and events on the workspace's own sessions."""

from __future__ import annotations

import uuid
from datetime import datetime
from decimal import Decimal
from typing import Any

from sqlalchemy import select

from app.core.ai_credits import CreditEntryKind
from app.core.constants import ActorType
from app.core.tenancy import TenantContext
from app.db.session import tenant_session
from app.models.ai_credits import AICreditAccount, AICreditEntry
from app.models.audit import AuditLog, DomainEvent
from app.models.notification import Notification
from app.services.ai_credit_service import SUBJECT, CreditLedger
from tests.integration.ai_usage.support import sys_ctx
from tests.integration.conftest import Workspace

__all__ = ["sys_ctx"]

D = Decimal


async def credit(
    ws: Workspace,
    kind: CreditEntryKind,
    amount: Decimal | int | str,
    *,
    source_key: str | None = None,
    reason: str | None = "Synthetic test credit",
    actor_label: str = "cli",
    new_cycle: bool = False,
    at: datetime | None = None,
    ctx: TenantContext | None = None,
) -> AICreditEntry:
    ctx = ctx or sys_ctx(ws)
    async with tenant_session(ctx, ws.sessions) as s:
        return await CreditLedger.on(ctx, s).credit(
            kind,
            D(amount),
            source_key=source_key or f"test:{uuid.uuid4()}",
            reason=reason,
            actor_label=actor_label,
            new_cycle=new_cycle,
            at=at,
        )


async def grant(ws: Workspace, amount: Decimal | int | str = 1500, **kw: Any) -> AICreditEntry:
    return await credit(ws, CreditEntryKind.GRANT, amount, **kw)


async def expire(ws: Workspace, source_key: str | None = None) -> AICreditEntry | None:
    ctx = sys_ctx(ws)
    async with tenant_session(ctx, ws.sessions) as s:
        return await CreditLedger.on(ctx, s).expire(source_key=source_key or f"exp:{uuid.uuid4()}")


async def account(ws: Workspace) -> AICreditAccount | None:
    async with tenant_session(sys_ctx(ws), ws.sessions) as s:
        return (await s.execute(select(AICreditAccount))).scalar_one_or_none()


async def balance(ws: Workspace) -> Decimal | None:
    row = await account(ws)
    return row.balance if row is not None else None


async def entries(ws: Workspace, kind: CreditEntryKind | None = None) -> list[AICreditEntry]:
    async with tenant_session(sys_ctx(ws), ws.sessions) as s:
        stmt = select(AICreditEntry).order_by(AICreditEntry.id)
        if kind is not None:
            stmt = stmt.where(AICreditEntry.kind == kind.value)
        return list((await s.execute(stmt)).scalars())


async def credit_events(ws: Workspace) -> list[DomainEvent]:
    async with tenant_session(sys_ctx(ws), ws.sessions) as s:
        stmt = (
            select(DomainEvent)
            .where(DomainEvent.type.like("ai_credits.%"))
            .order_by(DomainEvent.id)
        )
        return list((await s.execute(stmt)).scalars())


async def audits(ws: Workspace) -> list[AuditLog]:
    async with tenant_session(sys_ctx(ws), ws.sessions) as s:
        stmt = select(AuditLog).where(AuditLog.subject_type == SUBJECT).order_by(AuditLog.id)
        return list((await s.execute(stmt)).scalars())


async def notifications(ws: Workspace) -> list[Notification]:
    async with tenant_session(sys_ctx(ws), ws.sessions) as s:
        stmt = select(Notification).where(Notification.subject_type == "ai_credits")
        return list((await s.execute(stmt)).scalars())


def human(ws: Workspace) -> TenantContext:
    return TenantContext(tenant_id=ws.tenant_id, actor_type=ActorType.HUMAN, actor_id=ws.owner_id)

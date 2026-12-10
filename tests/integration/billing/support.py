"""Helpers for the Early access plan tests (#707): run the monthly cycle and read a workspace's
subscription, events and audit rows on its own sessions."""

from __future__ import annotations

from datetime import datetime

from sqlalchemy import select

from app.db.session import tenant_session
from app.models.audit import AuditLog, DomainEvent
from app.models.billing import WorkspaceSubscription
from app.services.early_access_service import CycleResult, EarlyAccessCycle
from tests.integration.ai_usage.support import sys_ctx
from tests.integration.conftest import Workspace


async def cycle(ws: Workspace, now: datetime | None = None) -> CycleResult:
    return await EarlyAccessCycle(ws.sessions).cycle_tenant(ws.tenant_id, now=now)


async def subscription(ws: Workspace) -> WorkspaceSubscription | None:
    async with tenant_session(sys_ctx(ws), ws.sessions) as s:
        return (await s.execute(select(WorkspaceSubscription))).scalar_one_or_none()


async def events_of(ws: Workspace, type_: str) -> list[DomainEvent]:
    async with tenant_session(sys_ctx(ws), ws.sessions) as s:
        stmt = select(DomainEvent).where(DomainEvent.type == type_).order_by(DomainEvent.id)
        return list((await s.execute(stmt)).scalars())


async def audits_of(ws: Workspace, subject_type: str) -> list[AuditLog]:
    async with tenant_session(sys_ctx(ws), ws.sessions) as s:
        stmt = select(AuditLog).where(AuditLog.subject_type == subject_type).order_by(AuditLog.id)
        return list((await s.execute(stmt)).scalars())

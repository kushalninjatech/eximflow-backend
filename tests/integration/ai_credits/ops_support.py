"""Helpers for the operator-side credits tests (#711): operator headers, request rows and the
`ops_audit` rows an action left."""

from __future__ import annotations

import uuid
from datetime import UTC, datetime
from decimal import Decimal

from sqlalchemy import select

from app.core.ai_credits import request_reference
from app.db.session import system_session, tenant_session
from app.models.ai_credits import AICreditRequest
from app.models.audit import AuditLog, DomainEvent
from app.models.platform_ops import OpsAudit
from tests.integration.ai_credits.support import sys_ctx
from tests.integration.conftest import Workspace

D = Decimal


async def add_request(
    ws: Workspace,
    *,
    reason: str = "Importing last year's invoices this week",
    balance: Decimal | int = 0,
    created_at: datetime | None = None,
    status: str = "open",
) -> AICreditRequest:
    """A credit request as #710 creates it (one open per workspace)."""
    request_id = uuid.uuid4()
    async with tenant_session(sys_ctx(ws), ws.sessions) as s:
        row = AICreditRequest(
            id=request_id,
            tenant_id=ws.tenant_id,
            reference=request_reference(request_id),
            status=status,
            reason=reason,
            balance_at_request=D(balance),
            created_by=ws.owner_id,
            created_at=created_at or datetime(2027, 1, 20, 9, 12, tzinfo=UTC),
        )
        s.add(row)
        await s.flush()
        return row


async def get_request(ws: Workspace, request_id: uuid.UUID) -> AICreditRequest:
    async with tenant_session(sys_ctx(ws), ws.sessions) as s:
        row = (
            await s.execute(select(AICreditRequest).where(AICreditRequest.id == request_id))
        ).scalar_one()
        return row


async def ops_audits(ws: Workspace) -> list[OpsAudit]:
    async with system_session(ws.sessions) as s:
        stmt = (
            select(OpsAudit)
            .where(OpsAudit.target_type == "workspace", OpsAudit.target_id == str(ws.tenant_id))
            .order_by(OpsAudit.at, OpsAudit.id)
        )
        return list((await s.execute(stmt)).scalars())


async def request_events(ws: Workspace) -> list[DomainEvent]:
    async with tenant_session(sys_ctx(ws), ws.sessions) as s:
        stmt = select(DomainEvent).where(DomainEvent.type == "ai_credit_request.resolved")
        return list((await s.execute(stmt)).scalars())


async def request_audits(ws: Workspace) -> list[AuditLog]:
    async with tenant_session(sys_ctx(ws), ws.sessions) as s:
        stmt = select(AuditLog).where(AuditLog.subject_type == "ai_credit_request")
        return list((await s.execute(stmt)).scalars())

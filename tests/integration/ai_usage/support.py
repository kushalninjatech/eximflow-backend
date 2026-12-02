"""Helpers for AI usage integration tests (ADR 0214): allowances, reads of the usage tables, and
recording on the workspace's own sessions."""

from __future__ import annotations

import uuid
from datetime import date, datetime
from decimal import Decimal
from typing import Any

from sqlalchemy import func, select, text, update

from app.core.ai_usage import AllowanceBehaviour, Meter
from app.core.constants import ActorType
from app.core.tenancy import TenantContext
from app.db.session import tenant_session
from app.models.ai_usage import AIUsageEvent, AIUsageMonthly
from app.models.tenant import Tenant
from app.repositories.activity import AuditRepository, EventRepository
from app.repositories.ai_usage import AIUsageRepository
from app.schemas.ai_usage import UsageRecorded
from app.services.ai_usage_service import AIUsageService, record_usage
from tests.integration.conftest import Workspace


def sys_ctx(ws: Workspace) -> TenantContext:
    return TenantContext(tenant_id=ws.tenant_id, actor_type=ActorType.SYSTEM)


async def set_allowance(
    ws: Workspace,
    meter: Meter,
    included: Decimal | int | None,
    behaviour: AllowanceBehaviour = AllowanceBehaviour.PAUSE,
) -> None:
    """As the plan would (billing / `scripts/ai_allowances.py`)."""
    ctx = sys_ctx(ws)
    async with tenant_session(ctx, ws.sessions) as s:
        service = AIUsageService(ctx, AIUsageRepository(s), AuditRepository(s), EventRepository(s))
        await service.set_allowance(
            meter, Decimal(included) if included is not None else None, behaviour=behaviour
        )


async def set_zone(ws: Workspace, zone: str) -> None:
    """`tenants` is global: the app role may update it in a system context."""
    async with tenant_session(sys_ctx(ws), ws.sessions) as s:
        await s.execute(update(Tenant).where(Tenant.id == ws.tenant_id).values(timezone=zone))


async def record(
    ws: Workspace,
    meter: Meter,
    quantity: Decimal | int,
    key: str,
    *,
    ctx: TenantContext | None = None,
    **kw: Any,
) -> UsageRecorded:
    return await record_usage(ctx or sys_ctx(ws), ws.sessions, meter, quantity, key, **kw)


async def monthly(ws: Workspace, meter: Meter, period: date) -> AIUsageMonthly | None:
    async with tenant_session(sys_ctx(ws), ws.sessions) as s:
        return (
            await s.execute(
                select(AIUsageMonthly).where(
                    AIUsageMonthly.meter == meter.value, AIUsageMonthly.period == period
                )
            )
        ).scalar_one_or_none()


async def used(ws: Workspace, meter: Meter) -> Decimal:
    """All usage of a meter, any period (sum of events)."""
    async with tenant_session(sys_ctx(ws), ws.sessions) as s:
        total = await s.scalar(
            select(func.coalesce(func.sum(AIUsageEvent.quantity), 0)).where(
                AIUsageEvent.meter == meter.value
            )
        )
    return Decimal(total or 0)


async def events(ws: Workspace, meter: Meter | None = None) -> list[AIUsageEvent]:
    async with tenant_session(sys_ctx(ws), ws.sessions) as s:
        stmt = select(AIUsageEvent).order_by(AIUsageEvent.occurred_at)
        if meter is not None:
            stmt = stmt.where(AIUsageEvent.meter == meter.value)
        return list((await s.execute(stmt)).scalars())


async def sql(ws: Workspace, statement: str, **params: Any) -> list[Any]:
    async with tenant_session(sys_ctx(ws), ws.sessions) as s:
        result = await s.execute(text(statement), params)
        return list(result.all()) if result.returns_rows else []


def key(meter: Meter, *parts: object) -> str:
    return ":".join([meter.value, *(str(p) for p in parts)])


def new_key(meter: Meter) -> str:
    return key(meter, "test", uuid.uuid4())


def at(year: int, month: int, day: int, hour: int = 12, minute: int = 0) -> datetime:
    from datetime import UTC

    return datetime(year, month, day, hour, minute, tzinfo=UTC)

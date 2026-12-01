"""Audit log + domain events: append and read back (tenant-scoped)."""

from __future__ import annotations

import uuid
from typing import Any

from sqlalchemy import select

from app.core.tenancy import TenantContext
from app.models.audit import AuditLog, DomainEvent
from app.repositories.base import BaseRepository


class AuditRepository(BaseRepository[AuditLog]):
    model = AuditLog

    async def record(
        self,
        ctx: TenantContext,
        *,
        action: str,
        subject_type: str,
        subject_id: uuid.UUID | None,
        summary: str | None = None,
        changes: dict[str, Any] | None = None,
        ai_run_id: uuid.UUID | None = None,
    ) -> AuditLog:
        return await self.add(
            AuditLog(
                tenant_id=ctx.tenant_id,
                actor_type=ctx.actor_type.value,
                actor_id=ctx.actor_id,
                action=action,
                subject_type=subject_type,
                subject_id=subject_id,
                summary=summary,
                changes=changes or {},
                request_id=ctx.request_id,
                ai_run_id=ai_run_id,
            )
        )

    async def search(
        self,
        *,
        subject_type: str | None,
        subject_id: uuid.UUID | None,
        actor_id: uuid.UUID | None,
        cursor: str | None,
        limit: int | None,
    ) -> tuple[list[AuditLog], str | None]:
        stmt = select(AuditLog)
        if subject_type:
            stmt = stmt.where(AuditLog.subject_type == subject_type)
        if subject_id:
            stmt = stmt.where(AuditLog.subject_id == subject_id)
        if actor_id:
            stmt = stmt.where(AuditLog.actor_id == actor_id)
        return await self.page(
            stmt,
            sort=[AuditLog.created_at, AuditLog.id],
            cursor=cursor,
            limit=limit,
            descending=True,
        )


class EventRepository(BaseRepository[DomainEvent]):
    model = DomainEvent

    async def append(
        self,
        ctx: TenantContext,
        *,
        type: str,
        subject_type: str,
        subject_id: uuid.UUID | None,
        payload: dict[str, Any] | None = None,
    ) -> DomainEvent:
        return await self.add(
            DomainEvent(
                tenant_id=ctx.tenant_id,
                type=type,
                subject_type=subject_type,
                subject_id=subject_id,
                actor_type=ctx.actor_type.value,
                actor_id=ctx.actor_id,
                payload=payload or {},
            )
        )

    async def feed(
        self,
        *,
        subject_type: str | None,
        subject_id: uuid.UUID | None,
        cursor: str | None,
        limit: int | None,
    ) -> tuple[list[DomainEvent], str | None]:
        stmt = select(DomainEvent)
        if subject_type:
            stmt = stmt.where(DomainEvent.subject_type == subject_type)
        if subject_id:
            stmt = stmt.where(DomainEvent.subject_id == subject_id)
        return await self.page(
            stmt,
            sort=[DomainEvent.created_at, DomainEvent.id],
            cursor=cursor,
            limit=limit,
            descending=True,
        )

"""Maintenance calls (ADR 0042): partition creation and purges through SECURITY DEFINER functions
(the app role owns no tables and can't delete across tenants), and the tenant list beat fans out
over (`tenants` is a global table the app role may read)."""

from __future__ import annotations

import builtins
import uuid
from datetime import date, datetime

from sqlalchemy import select, text, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.constants import TenantStatus
from app.core.document_constants import RenderStatus
from app.models.document import Document
from app.models.tenant import Tenant
from app.repositories.base import BaseRepository

# Partition functions by the tables they cover (migrations 0004, 0015, 0020, 0120, 0121, 0123).
PARTITION_FUNCTIONS: dict[str, tuple[str, ...]] = {
    "ensure_ai_log_partitions": ("ai_runs", "llm_calls"),
    "ensure_message_partitions": ("messages",),
    "ensure_log_partitions": ("audit_log", "domain_events"),
    "ensure_ai_usage_partitions": ("ai_usage_events",),
    "ensure_desk_turn_partitions": ("desk_turns",),
    "ensure_shadow_partitions": ("shadow_runs",),
}


class MaintenanceRepository:
    def __init__(self, db: AsyncSession) -> None:
        self.db = db

    async def ensure_partitions(self, *, first_month: date, months: int) -> dict[str, int]:
        """Create missing monthly partitions; returns how many each function created."""
        out: dict[str, int] = {}
        for fn in PARTITION_FUNCTIONS:
            created = await self.db.execute(
                text(f"SELECT {fn}(:start, :months)"), {"start": first_month, "months": months}
            )
            out[fn] = int(created.scalar_one())
        return out

    async def purge_idempotency_keys(self, *, at: datetime, limit: int) -> int:
        result = await self.db.execute(
            text("SELECT purge_expired_idempotency_keys(:at, :n)"), {"at": at, "n": limit}
        )
        return int(result.scalar_one())

    async def purge_webhook_events(self, *, before: datetime, limit: int) -> int:
        result = await self.db.execute(
            text("SELECT purge_webhook_events(:before, :n)"), {"before": before, "n": limit}
        )
        return int(result.scalar_one())

    async def active_tenant_ids(self, *, limit: int) -> builtins.list[uuid.UUID]:
        stmt = (
            select(Tenant.id)
            .where(Tenant.status == TenantStatus.ACTIVE.value)
            # --- #714 platform holds (ADR 0704): a held workspace's fan-outs wait for release.
            .where(Tenant.platform_hold.is_(None))
            .order_by(Tenant.id)
            .limit(limit)
        )
        return list((await self.db.execute(stmt)).scalars())


class StuckDocumentRepository(BaseRepository[Document]):
    model = Document

    async def claim_stuck_pending(
        self, *, before: datetime, now: datetime, limit: int
    ) -> builtins.list[uuid.UUID]:
        """Documents still `pending` render since before `before` (the queue lost their task).
        Touches them so the next sweep waits another full interval."""
        stmt = (
            update(Document)
            .where(
                Document.id.in_(
                    select(Document.id)
                    .where(
                        Document.render_status == RenderStatus.PENDING.value,
                        Document.updated_at < before,
                    )
                    .order_by(Document.updated_at)
                    .limit(limit)
                    .with_for_update(skip_locked=True)
                )
            )
            .values(updated_at=now)
            .returning(Document.id)
            .execution_options(synchronize_session=False)
        )
        return list((await self.db.execute(stmt)).scalars())

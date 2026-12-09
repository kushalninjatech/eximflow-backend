"""Platform insights reads and writes (#708, ADR 0703).

- `TenantInsightsReader`: the per-workspace counts, on a **tenant** session (RLS scopes every
  query to that workspace). It selects counts, timestamps, meter keys and amounts only, never a
  content column. Every query on a partitioned table (`audit_log`, `domain_events`,
  `ai_usage_events`, `ai_runs`) is bounded by a time range.
- `OpsWorkspaceStatRepository`: the global snapshot table and the `tenants` fields operators see
  (name, slug, country, created_at), on a **system** session. Never a tenant table.
"""

from __future__ import annotations

import builtins
import uuid
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import date, datetime
from decimal import Decimal
from typing import Any

from sqlalchemy import distinct, func, select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.ai_credits import CreditEntryKind, CreditRequestStatus
from app.core.constants import ActorType, MembershipStatus, TenantStatus
from app.models.ai_credits import AICreditAccount, AICreditEntry, AICreditRequest
from app.models.ai_usage import AIUsageEvent
from app.models.approval import Approval
from app.models.audit import AuditLog, DomainEvent
from app.models.billing import WorkspaceSubscription
from app.models.document import Document
from app.models.membership import Membership
from app.models.ops_insights import OpsWorkspaceStat
from app.models.party import Party
from app.models.shipment import Shipment
from app.models.tenant import Tenant
from app.repositories.ai_usage import AIUsageRepository

ZERO = Decimal(0)


@dataclass(frozen=True, slots=True)
class CreditAccountFigures:
    balance: Decimal
    cycle_credited: Decimal
    cycle_started_at: datetime


@dataclass(frozen=True, slots=True)
class CreditUse:
    """Usage entries: `used` = charged + unfunded (sum of -amount + unfunded), `unfunded` alone."""

    used: Decimal
    unfunded: Decimal


@dataclass(frozen=True, slots=True)
class MeterFigures:
    quantity: Decimal
    credits: Decimal
    cost_usd: Decimal


@dataclass(frozen=True, slots=True)
class WorkspaceInfo:
    """What operators see of a workspace: its own name, slug, country and age (from `tenants`)."""

    workspace_id: uuid.UUID
    name: str
    slug: str
    country: str
    created_at: datetime
    status: str
    is_platform: bool


@dataclass(frozen=True, slots=True)
class DayFigures:
    """The narrow per-day columns range sums need."""

    workspace_id: uuid.UUID
    day: date
    cost_usd_mtd: Decimal
    credits_used_day: Decimal
    credits_unfunded_day: Decimal
    ai_events: int


class TenantInsightsReader:
    """Counts for one workspace, on its own tenant session (RLS applies)."""

    def __init__(self, db: AsyncSession) -> None:
        self.db = db

    async def members(self) -> int:
        stmt = select(func.count()).where(Membership.status == MembershipStatus.ACTIVE.value)
        return int(await self.db.scalar(stmt) or 0)

    async def plan_code(self) -> str | None:
        return await self.db.scalar(select(WorkspaceSubscription.plan_code).limit(1))

    async def active_members(self, start: datetime, end: datetime) -> int:
        """Distinct people who changed something in [start, end)."""
        stmt = select(func.count(distinct(AuditLog.actor_id))).where(
            AuditLog.created_at >= start,
            AuditLog.created_at < end,
            AuditLog.actor_type == ActorType.HUMAN.value,
            AuditLog.actor_id.is_not(None),
        )
        return int(await self.db.scalar(stmt) or 0)

    async def last_active_at(self, since: datetime, end: datetime) -> datetime | None:
        stmt = select(func.max(AuditLog.created_at)).where(
            AuditLog.created_at >= since,
            AuditLog.created_at < end,
            AuditLog.actor_type == ActorType.HUMAN.value,
            AuditLog.actor_id.is_not(None),
        )
        return await self.db.scalar(stmt)

    async def ai_events(self, start: datetime, end: datetime) -> int:
        stmt = select(func.count()).where(
            AIUsageEvent.occurred_at >= start, AIUsageEvent.occurred_at < end
        )
        return int(await self.db.scalar(stmt) or 0)

    async def events_by_family(self, start: datetime, end: datetime) -> dict[str, int]:
        family = func.split_part(DomainEvent.type, ".", 1)
        stmt = (
            select(family, func.count())
            .where(DomainEvent.created_at >= start, DomainEvent.created_at < end)
            .group_by(family)
            .order_by(family)
        )
        return {str(f): int(n) for f, n in (await self.db.execute(stmt)).all()}

    async def meters(self, start: datetime, end: datetime) -> dict[str, MeterFigures]:
        """Per meter in [start, end): quantity and model cost (the rollup's own sum of events
        and their `ai_runs`), plus credits spent (usage entries, charged + unfunded)."""
        usage = AIUsageRepository(self.db)
        cost_rows = await usage.meter_costs(start, end)
        credit_stmt = (
            select(AICreditEntry.meter, func.sum(-AICreditEntry.amount + AICreditEntry.unfunded))
            .where(
                AICreditEntry.kind == CreditEntryKind.USAGE.value,
                AICreditEntry.created_at >= start,
                AICreditEntry.created_at < end,
                AICreditEntry.meter.is_not(None),
            )
            .group_by(AICreditEntry.meter)
        )
        credits = {str(m): Decimal(c) for m, c in (await self.db.execute(credit_stmt)).all()}
        out: dict[str, MeterFigures] = {}
        for meter, quantity, _events, cost in cost_rows:
            out[meter] = MeterFigures(quantity, credits.pop(meter, ZERO), cost)
        for meter, spent in credits.items():
            out[meter] = MeterFigures(ZERO, spent, ZERO)
        return dict(sorted(out.items()))

    async def cost_usd(self, start: datetime, end: datetime) -> Decimal:
        """All model cost in [start, end), metered or not (the cost report's `task_costs`)."""
        rows = await AIUsageRepository(self.db).task_costs(start, end)
        return sum((cost for _task, _runs, cost in rows), ZERO)

    async def credit_account(self) -> CreditAccountFigures | None:
        row = (
            await self.db.execute(
                select(
                    AICreditAccount.balance,
                    AICreditAccount.cycle_credited,
                    AICreditAccount.cycle_started_at,
                )
            )
        ).first()
        return None if row is None else CreditAccountFigures(row[0], row[1], row[2])

    async def credit_use(self, start: datetime, end: datetime) -> CreditUse:
        stmt = select(
            func.coalesce(func.sum(-AICreditEntry.amount + AICreditEntry.unfunded), 0),
            func.coalesce(func.sum(AICreditEntry.unfunded), 0),
        ).where(
            AICreditEntry.kind == CreditEntryKind.USAGE.value,
            AICreditEntry.created_at >= start,
            AICreditEntry.created_at < end,
        )
        used, unfunded = (await self.db.execute(stmt)).one()
        return CreditUse(Decimal(used), Decimal(unfunded))

    async def open_credit_requests(self) -> int:
        stmt = select(func.count()).where(AICreditRequest.status == CreditRequestStatus.OPEN.value)
        return int(await self.db.scalar(stmt) or 0)

    async def funnel(
        self, columns: frozenset[str], *, ai_since: datetime, end: datetime
    ) -> dict[str, datetime | None]:
        """The funnel timestamps named in `columns` (snapshot column names) before `end`."""
        out: dict[str, datetime | None] = {}
        if "first_party_at" in columns:
            out["first_party_at"] = await self.first_party_at(end)
        if "first_shipment_at" in columns:
            out["first_shipment_at"] = await self.first_shipment_at(end)
        if "first_document_issued_at" in columns:
            out["first_document_issued_at"] = await self.first_document_issued_at(end)
        if "first_ai_use_at" in columns:
            out["first_ai_use_at"] = await self.first_ai_use_at(ai_since, end)
        if "first_approval_at" in columns:
            out["first_approval_at"] = await self.first_approval_at(end)
        return out

    async def first_party_at(self, end: datetime) -> datetime | None:
        return await self.db.scalar(
            select(func.min(Party.created_at)).where(Party.created_at < end)
        )

    async def first_shipment_at(self, end: datetime) -> datetime | None:
        return await self.db.scalar(
            select(func.min(Shipment.created_at)).where(Shipment.created_at < end)
        )

    async def first_document_issued_at(self, end: datetime) -> datetime | None:
        return await self.db.scalar(
            select(func.min(Document.locked_at)).where(Document.locked_at < end)
        )

    async def first_ai_use_at(self, since: datetime, end: datetime) -> datetime | None:
        return await self.db.scalar(
            select(func.min(AIUsageEvent.occurred_at)).where(
                AIUsageEvent.occurred_at >= since, AIUsageEvent.occurred_at < end
            )
        )

    async def first_approval_at(self, end: datetime) -> datetime | None:
        return await self.db.scalar(
            select(func.min(Approval.decided_at)).where(Approval.decided_at < end)
        )


# Operators see active workspaces, never the platform's own (suspended, held and deleted ones
# drop out of the insights).
VISIBLE = (Tenant.is_platform.is_(False), Tenant.status == TenantStatus.ACTIVE.value)


class OpsWorkspaceStatRepository:
    """The global snapshot table, on a system session."""

    def __init__(self, db: AsyncSession) -> None:
        self.db = db

    # ------------------------------------------------------------ the collector

    async def workspace(self, workspace_id: uuid.UUID) -> WorkspaceInfo | None:
        row = (
            await self.db.execute(
                select(
                    Tenant.id,
                    Tenant.name,
                    Tenant.slug,
                    Tenant.country,
                    Tenant.created_at,
                    Tenant.status,
                    Tenant.is_platform,
                ).where(Tenant.id == workspace_id)
            )
        ).first()
        return None if row is None else WorkspaceInfo(*row)

    async def collectable_ids(self, *, limit: int) -> builtins.list[uuid.UUID]:
        """Active workspaces, the platform's own excluded."""
        stmt = (
            select(Tenant.id)
            .where(Tenant.status == TenantStatus.ACTIVE.value, Tenant.is_platform.is_(False))
            .order_by(Tenant.id)
            .limit(limit)
        )
        return list((await self.db.execute(stmt)).scalars())

    async def count_collectable(self) -> int:
        stmt = select(func.count()).where(
            Tenant.status == TenantStatus.ACTIVE.value, Tenant.is_platform.is_(False)
        )
        return int(await self.db.scalar(stmt) or 0)

    async def latest_on_or_before(
        self, workspace_id: uuid.UUID, day: date
    ) -> OpsWorkspaceStat | None:
        stmt = (
            select(OpsWorkspaceStat)
            .where(OpsWorkspaceStat.workspace_id == workspace_id, OpsWorkspaceStat.day <= day)
            .order_by(OpsWorkspaceStat.day.desc())
            .limit(1)
        )
        return (await self.db.execute(stmt)).scalar_one_or_none()

    async def upsert(self, values: Mapping[str, Any]) -> None:
        """One row per (workspace, day); a re-run overwrites it with the recomputed values."""
        stmt = insert(OpsWorkspaceStat).values(dict(values))
        keys = {"workspace_id", "day"}
        stmt = stmt.on_conflict_do_update(
            index_elements=["workspace_id", "day"],
            set_={k: stmt.excluded[k] for k in values if k not in keys},
        )
        await self.db.execute(stmt)

    # ------------------------------------------------------------ operator reads

    async def get(self, workspace_id: uuid.UUID, day: date) -> OpsWorkspaceStat | None:
        return await self.db.get(OpsWorkspaceStat, (workspace_id, day))

    async def visible_workspace(self, workspace_id: uuid.UUID) -> WorkspaceInfo | None:
        info = await self.workspace(workspace_id)
        if info is None or info.is_platform or info.status != TenantStatus.ACTIVE.value:
            return None
        return info

    async def latest_in_range(
        self, start: date, end: date, *, workspace_id: uuid.UUID | None = None
    ) -> builtins.list[tuple[OpsWorkspaceStat, WorkspaceInfo]]:
        """Each visible workspace's latest snapshot with `start <= day <= end`."""
        stmt = (
            select(
                OpsWorkspaceStat,
                Tenant.id,
                Tenant.name,
                Tenant.slug,
                Tenant.country,
                Tenant.created_at,
                Tenant.status,
                Tenant.is_platform,
            )
            .join(Tenant, Tenant.id == OpsWorkspaceStat.workspace_id)
            .where(OpsWorkspaceStat.day >= start, OpsWorkspaceStat.day <= end, *VISIBLE)
        ).order_by(OpsWorkspaceStat.workspace_id, OpsWorkspaceStat.day.desc())
        stmt = stmt.distinct(OpsWorkspaceStat.workspace_id)
        if workspace_id is not None:
            stmt = stmt.where(OpsWorkspaceStat.workspace_id == workspace_id)
        return [(row[0], WorkspaceInfo(*row[1:])) for row in (await self.db.execute(stmt)).all()]

    async def day_figures(
        self, start: date, end: date, *, workspace_id: uuid.UUID | None = None
    ) -> builtins.list[DayFigures]:
        """The narrow per-day columns of visible workspaces, ordered by workspace and day."""
        stmt = (
            select(
                OpsWorkspaceStat.workspace_id,
                OpsWorkspaceStat.day,
                OpsWorkspaceStat.cost_usd_mtd,
                OpsWorkspaceStat.credits_used_day,
                OpsWorkspaceStat.credits_unfunded_day,
                OpsWorkspaceStat.ai_events,
            )
            .join(Tenant, Tenant.id == OpsWorkspaceStat.workspace_id)
            .where(OpsWorkspaceStat.day >= start, OpsWorkspaceStat.day <= end, *VISIBLE)
        ).order_by(OpsWorkspaceStat.workspace_id, OpsWorkspaceStat.day)
        if workspace_id is not None:
            stmt = stmt.where(OpsWorkspaceStat.workspace_id == workspace_id)
        return [DayFigures(*row) for row in (await self.db.execute(stmt)).all()]

    async def days(
        self, workspace_id: uuid.UUID, start: date, end: date
    ) -> builtins.list[OpsWorkspaceStat]:
        stmt = (
            select(OpsWorkspaceStat)
            .where(
                OpsWorkspaceStat.workspace_id == workspace_id,
                OpsWorkspaceStat.day >= start,
                OpsWorkspaceStat.day <= end,
            )
            .order_by(OpsWorkspaceStat.day)
        )
        return list((await self.db.execute(stmt)).scalars())

    async def signups(self, start: datetime, end: datetime) -> builtins.list[datetime]:
        """`created_at` of visible workspaces created in [start, end)."""
        stmt = select(Tenant.created_at).where(
            Tenant.created_at >= start, Tenant.created_at < end, *VISIBLE
        )
        return list((await self.db.execute(stmt)).scalars())

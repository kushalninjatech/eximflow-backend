"""The free Early access plan and its monthly AI credit grant (ticket #707, ADR 0435 / 0702).

`EarlyAccessService.on(ctx, session).ensure_cycle()` works inside the caller's tenant transaction
as system code. It puts the workspace on `early_access` when it has no subscription yet, and once
per calendar month in the workspace's time zone (ADR 0214's usage period) lapses the unused
credits (unless roll-over is on) and posts the month's grant. Workspace creation, provisioning
and the hourly cycle job all call it; the source keys `grant:early_access:<YYYY-MM>` and
`expiry:<YYYY-MM>` make every re-run post nothing twice. The grant and roll-over come from the
workspace's effective credit policy (#741); a grant raised from /ops during the month tops the
month up once with the difference (`grant:early_access:<YYYY-MM>:topup`).

`EarlyAccessCycle` is the job: `fan_out` enqueues one tenant task per active workspace (not the
platform workspace); `cycle_tenant` runs `ensure_cycle` in that workspace's transaction.
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from datetime import datetime
from decimal import Decimal

from app.clients.queue.base import TaskQueue
from app.core import clock, copy
from app.core.ai_credits import ZERO, CreditEntryKind
from app.core.ai_usage import format_period, period_bounds, period_of
from app.core.billing_constants import (
    EARLY_ACCESS_PLAN,
    BillingProviderKey,
    SubscriptionStatus,
)
from app.core.constants import ActorType, AuditAction
from app.core.logging import get_logger
from app.core.tenancy import TenantContext
from app.db.session import DbSession, SessionMaker, system_session, tenant_session
from app.models.billing import WorkspaceSubscription
from app.models.tenant import Tenant
from app.repositories.activity import AuditRepository, EventRepository
from app.repositories.ai_credits import AICreditRepository
from app.repositories.billing import BillingPlanRepository, WorkspaceSubscriptionRepository
from app.repositories.identity import TenantRepository
from app.repositories.maintenance import MaintenanceRepository
from app.services.ai_credit_policy_service import load_effective_policy
from app.services.ai_credit_service import SYSTEM_LABEL, CreditLedger

log = get_logger("early_access")

SUBJECT = "workspace_subscription"
STARTED_EVENT = "subscription.started"
CYCLE_SCAN_TASK = "eximflow.ai_credits.cycle_scan"
CYCLE_TENANT_TASK = "eximflow.ai_credits.cycle_tenant"


def grant_key(period: str) -> str:
    return f"grant:{EARLY_ACCESS_PLAN}:{period}"


def expiry_key(period: str) -> str:
    return f"expiry:{period}"


def top_up_key(period: str) -> str:
    """The one mid-period raise of the monthly grant (#741)."""
    return f"{grant_key(period)}:topup"


@dataclass(frozen=True)
class CycleResult:
    granted: Decimal
    expired: Decimal
    created_subscription: bool
    skipped: str | None = None


class EarlyAccessService:
    """`EarlyAccessService.on(ctx, session)`: the workspace's plan and monthly grant."""

    def __init__(self, ctx: TenantContext, session: DbSession) -> None:
        # Always the system's work, whoever's transaction it runs in.
        self._ctx = TenantContext(tenant_id=ctx.tenant_id, actor_type=ActorType.SYSTEM)
        self._tenants = TenantRepository(session)
        self._subscriptions = WorkspaceSubscriptionRepository(session)
        self._plans = BillingPlanRepository(session)
        self._credits = AICreditRepository(session)
        self._ledger = CreditLedger.on(self._ctx, session)
        self._audit = AuditRepository(session)
        self._events = EventRepository(session)

    @classmethod
    def on(cls, ctx: TenantContext, session: DbSession) -> EarlyAccessService:
        return cls(ctx, session)

    async def _policy(self) -> tuple[Decimal, bool]:
        """(monthly grant, roll-over). The one place the credit policy is read: the workspace's
        effective policy (#741, ADR 0760), the /ops platform default with its override. The
        plan's `monthly_credit_grant` entitlement is no longer read."""
        policy = await load_effective_policy(self._credits.db)
        return policy.monthly_grant, policy.rollover

    async def ensure_cycle(self, *, now: datetime | None = None) -> CycleResult:
        at = now or clock.now()
        tenant = await self._tenants.get(self._ctx.tenant_id)
        if tenant is None:
            return CycleResult(ZERO, ZERO, created_subscription=False, skipped="missing")
        if tenant.is_platform:
            return CycleResult(ZERO, ZERO, created_subscription=False, skipped="platform")
        if tenant.platform_hold is not None:
            # --- #713: a workspace on hold (pending approval included) gets no plan and no grant,
            # and no subscription row is written, so the release's first `ensure_cycle` starts the
            # plan and grants the month it runs in (never waits for the next period).
            return CycleResult(ZERO, ZERO, created_subscription=False, skipped="held")
        period = period_of(at, tenant.timezone)
        start, end = period_bounds(period, tenant.timezone)
        subscription = await self._subscriptions.get_mine(lock=True)
        created = subscription is None
        if subscription is None:
            subscription = await self._start(tenant, start, end)
        elif subscription.plan_code != EARLY_ACCESS_PLAN:
            return CycleResult(ZERO, ZERO, created_subscription=False, skipped="other_plan")
        elif (
            subscription.current_period_start is not None
            and start <= subscription.current_period_start
        ):
            # Not after the period last granted: a time zone moved behind it (e.g. UTC to New
            # York near a month end) applies from the next period only, never re-runs one.
            if start == subscription.current_period_start:
                return await self._top_up(format_period(period), at)
            return CycleResult(ZERO, ZERO, created_subscription=False)
        grant, rollover = await self._policy()
        if grant <= ZERO:
            return CycleResult(ZERO, ZERO, created_subscription=created, skipped="no_grant")
        label = format_period(period)
        if await self._credits.entry_by_key(grant_key(label)) is not None:
            return CycleResult(ZERO, ZERO, created_subscription=created)
        expired = ZERO
        # A workspace joining the plan keeps what it already holds (credits added before the
        # plan): only a balance from an earlier early-access cycle lapses.
        if not rollover and not created:
            lapsed = await self._ledger.expire(source_key=expiry_key(label), at=at)
            expired = -lapsed.amount if lapsed is not None else ZERO
        await self._ledger.credit(
            CreditEntryKind.GRANT,
            grant,
            source_key=grant_key(label),
            reason=copy.EARLY_ACCESS["grant_reason"],
            actor_label=SYSTEM_LABEL,
            new_cycle=True,
            at=start,
        )
        subscription.current_period_start = start
        subscription.current_period_end = end
        await self._subscriptions.flush()
        log.info("early_access_granted", period=label, rollover=rollover)
        return CycleResult(grant, expired, created_subscription=created)

    async def _top_up(self, label: str, at: datetime) -> CycleResult:
        """The grant was raised from /ops during the current period (#741): post the difference
        now, once per period (`grant:early_access:<YYYY-MM>:topup`). The month's grant entry is
        never re-posted or changed; a lowered grant or a roll-over change waits for the next
        cycle; a second raise in the same month waits too (an operator top-up, #711, covers it)."""
        grant, _ = await self._policy()
        key = top_up_key(label)
        if grant <= ZERO or await self._credits.entry_by_key(key) is not None:
            return CycleResult(ZERO, ZERO, created_subscription=False)
        posted = await self._credits.entry_by_key(grant_key(label))
        difference = grant - (posted.amount if posted is not None else ZERO)
        if difference <= ZERO:
            return CycleResult(ZERO, ZERO, created_subscription=False)
        await self._ledger.credit(
            CreditEntryKind.GRANT,
            difference,
            source_key=key,
            reason=copy.AI_CREDIT_POLICY["grant_top_up_reason"],
            actor_label=SYSTEM_LABEL,
            at=at,
        )
        log.info("early_access_grant_topped_up", period=label)
        return CycleResult(difference, ZERO, created_subscription=False)

    async def _start(self, tenant: Tenant, start: datetime, end: datetime) -> WorkspaceSubscription:
        subscription = await self._subscriptions.add(
            WorkspaceSubscription(
                tenant_id=tenant.id,
                plan_code=EARLY_ACCESS_PLAN,
                currency=tenant.base_currency,
                status=SubscriptionStatus.ACTIVE.value,
                provider=BillingProviderKey.FAKE.value,
                current_period_start=start,
                current_period_end=end,
            )
        )
        await self._audit.record(
            self._ctx,
            action=AuditAction.CREATE,
            subject_type=SUBJECT,
            subject_id=subscription.id,
            summary=copy.EARLY_ACCESS["audit_subscription_started"].format(
                plan=copy.EARLY_ACCESS["plan_name"]
            ),
            changes={"plan_code": EARLY_ACCESS_PLAN, "status": SubscriptionStatus.ACTIVE.value},
        )
        await self._events.append(
            self._ctx,
            type=STARTED_EVENT,
            subject_type=SUBJECT,
            subject_id=subscription.id,
            payload={"plan_code": EARLY_ACCESS_PLAN, "currency": tenant.base_currency},
        )
        log.info("early_access_subscription_started")
        return subscription


class EarlyAccessCycle:
    """The hourly job: one tenant task per active workspace, each idempotent."""

    def __init__(self, sessions: SessionMaker, *, max_tenants: int = 5000) -> None:
        self._sessions = sessions
        self._max_tenants = max_tenants

    async def tenant_ids(self) -> list[uuid.UUID]:
        """Active workspaces (held ones wait for release, #714), never the platform workspace."""
        async with system_session(self._sessions) as s:
            ids = await MaintenanceRepository(s).active_tenant_ids(limit=self._max_tenants)
            tenants = await TenantRepository(s).get_many(ids)
        platform = {t.id for t in tenants if t.is_platform}
        return [i for i in ids if i not in platform]

    async def fan_out(self, queue: TaskQueue) -> int:
        tenants = await self.tenant_ids()
        for tenant_id in tenants:
            ctx = TenantContext(tenant_id=tenant_id, actor_type=ActorType.SYSTEM)
            await queue.enqueue(CYCLE_TENANT_TASK, ctx, {})
        return len(tenants)

    async def cycle_tenant(
        self, tenant_id: uuid.UUID, *, now: datetime | None = None
    ) -> CycleResult:
        ctx = TenantContext(tenant_id=tenant_id, actor_type=ActorType.SYSTEM)
        async with tenant_session(ctx, self._sessions) as s:
            return await EarlyAccessService.on(ctx, s).ensure_cycle(now=now)

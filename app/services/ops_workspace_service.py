"""Operator view of workspaces (#715, ADR 0704): list and detail with plan, hold, members,
credits and this month's AI usage, plus suspend and resume.

Reads fan out like `ai_cost_report`: one system read of `tenants` (so held and pending
workspaces are listed too), then one short tenant transaction per workspace for members,
credits and usage. The list takes the newest `limit` workspaces (the route caps `limit` at 500; there is no
offset yet), fine at early-access scale.
Nothing from inside a workspace but its members and AI usage is read: no parties, shipments,
documents, messages or files. Suspend and resume go through `WorkspaceHoldService` (#714);
this service writes the `ops_audit` row after it.
"""

from __future__ import annotations

import uuid
from datetime import timedelta
from decimal import Decimal

from app.core import clock
from app.core.ai_credit_policy import CreditPolicy, effective_policy
from app.core.ai_credits import CreditState, credit_state
from app.core.ai_usage import Meter, format_period, period_bounds, period_of
from app.core.constants import ActorType, MembershipStatus, Role, TenantStatus
from app.core.platform_ops_constants import (
    PLATFORM_TENANT_ID,
    OpsAuditAction,
    OpsAuditTarget,
    PlatformHold,
)
from app.core.tenancy import TenantContext
from app.db.session import DbSession, SessionMaker, system_session, tenant_session
from app.models.tenant import Tenant
from app.repositories.ai_credit_ops import AICreditOpsRepository
from app.repositories.ai_credit_policy import AICreditPolicyRepository
from app.repositories.ai_usage import AIUsageRepository
from app.repositories.billing import WorkspaceSubscriptionRepository
from app.repositories.ops_workspaces import OpsWorkspaceRepository
from app.repositories.platform_ops import PlatformOpsRepository
from app.schemas.ops_ai_override import OpsAIOverrideRead
from app.schemas.ops_workspaces import (
    OpsMemberRead,
    OpsUsageLine,
    OpsWorkspaceDetail,
    OpsWorkspaceRow,
)
from app.schemas.platform_ops import Operator
from app.services.ai_credit_ops_service import workspace_not_found
from app.services.ai_credit_policy_service import (
    load_defaults,
    load_effective_policy,
    override_of,
)
from app.services.ops_ai_override_service import read_override
from app.services.platform_ops_service import PlatformOpsService
from app.services.workspace_hold_service import InTxn, WorkspaceHoldService, current_hold

MAX_TENANTS = 5000
OPERATOR_LABEL = "operator"
ACTIVE_WINDOW = timedelta(days=90)
HOLD_ANY = "any"
HOLD_NONE = "none"


def _ctx(tenant_id: uuid.UUID) -> TenantContext:
    return TenantContext(tenant_id=tenant_id, actor_type=ActorType.SYSTEM)


def _row(
    tenant: Tenant,
    *,
    plan_code: str | None,
    members: int,
    state: CreditState,
    balance: Decimal | None,
) -> dict[str, object]:
    return {
        "tenant_id": tenant.id,
        "name": tenant.name,
        "slug": tenant.slug,
        "country": tenant.country,
        "base_currency": tenant.base_currency,
        "created_at": tenant.created_at,
        "status": tenant.status,
        "hold": current_hold(tenant),
        "hold_since": tenant.platform_hold_at,
        "plan_code": plan_code,
        "members": members,
        "credit_state": state,
        "credits_balance": balance,
    }


class OpsWorkspaceService:
    def __init__(self, sessions: SessionMaker) -> None:
        self._sessions = sessions
        self._holds = WorkspaceHoldService(sessions)

    async def list(
        self, *, q: str | None, hold: str, include_deleted: bool, limit: int
    ) -> list[OpsWorkspaceRow]:
        """Newest first. `hold`: `any`, `none` or one of the holds."""
        async with system_session(self._sessions) as s:
            tenants = await OpsWorkspaceRepository(s).tenants(
                q=q.strip() if q else None,
                hold=None if hold in (HOLD_ANY, HOLD_NONE) else PlatformHold(hold),
                no_hold=hold == HOLD_NONE,
                include_deleted=include_deleted,
                limit=min(limit, MAX_TENANTS),
            )
            defaults = await load_defaults(s)  # once; each row adds only its own override
        return [await self._summary(t, defaults) for t in tenants]

    async def detail(self, tenant_id: uuid.UUID) -> OpsWorkspaceDetail:
        async with system_session(self._sessions) as s:
            tenant = await OpsWorkspaceRepository(s).tenant(tenant_id)
            if tenant is None or tenant.is_platform or tenant.id == PLATFORM_TENANT_ID:
                raise workspace_not_found()
            ai_override = await read_override(s, tenant.id)  # #716: global table
        return await self._detail(tenant, ai_override)

    async def suspend(
        self, operator: Operator, tenant_id: uuid.UUID, reason: str
    ) -> OpsWorkspaceDetail:
        await self._holds.hold(
            tenant_id,
            PlatformHold.SUSPENDED,
            reason=reason,
            actor_label=OPERATOR_LABEL,
            in_txn=self._audit(
                operator, tenant_id, OpsAuditAction.WORKSPACE_SUSPENDED, {"reason": reason}
            ),
        )
        return await self.detail(tenant_id)

    async def resume(
        self, operator: Operator, tenant_id: uuid.UUID, note: str | None
    ) -> OpsWorkspaceDetail:
        await self._holds.release(
            tenant_id,
            expected=PlatformHold.SUSPENDED,
            note=note,
            actor_label=OPERATOR_LABEL,
            in_txn=self._audit(
                operator, tenant_id, OpsAuditAction.WORKSPACE_RESUMED, {"note": note}
            ),
        )
        return await self.detail(tenant_id)

    @staticmethod
    def _audit(
        operator: Operator,
        tenant_id: uuid.UUID,
        action: OpsAuditAction,
        details: dict[str, object],
    ) -> InTxn:
        """The `ops_audit` write, run inside the hold's own transaction (atomic with it)."""

        async def write(db: DbSession) -> None:
            await PlatformOpsService.audit(
                PlatformOpsRepository(db),
                actor=operator,
                action=action,
                target_type=OpsAuditTarget.WORKSPACE,
                target_id=str(tenant_id),
                details=details,
            )

        return write

    # ------------------------------------------------------------ reads

    async def _summary(self, tenant: Tenant, defaults: CreditPolicy) -> OpsWorkspaceRow:
        if tenant.status == TenantStatus.DELETED.value:
            return OpsWorkspaceRow(
                **_row(
                    tenant, plan_code=None, members=0, state=CreditState.NOT_METERED, balance=None
                )
            )
        async with tenant_session(_ctx(tenant.id), self._sessions) as db:
            repo = OpsWorkspaceRepository(db)
            sub = await WorkspaceSubscriptionRepository(db).get_mine()
            account = await repo.credit_account()
            policy = effective_policy(
                defaults, override_of(await AICreditPolicyRepository(db).override())
            )
            return OpsWorkspaceRow(
                **_row(
                    tenant,
                    plan_code=sub.plan_code if sub is not None else None,
                    members=await repo.active_member_count(),
                    state=credit_state(
                        account.balance if account else None,
                        account.cycle_credited if account else None,
                        policy.low_ratio,
                    ),
                    balance=account.balance if account else None,
                )
            )

    async def _detail(self, tenant: Tenant, ai_override: OpsAIOverrideRead) -> OpsWorkspaceDetail:
        now = clock.now()
        period = period_of(now, tenant.timezone)
        base = _row(tenant, plan_code=None, members=0, state=CreditState.NOT_METERED, balance=None)
        extra: dict[str, object] = {
            "hold_reason": tenant.platform_hold_reason,
            "timezone": tenant.timezone,
            "trade_roles": list(tenant.trade_roles or []),
            "members_list": [],
            "credits_cycle_started_at": None,
            "credits_cycle_credited": None,
            "credits_used_cycle": Decimal(0),
            "open_credit_request_reference": None,
            "usage_period": format_period(period),
            "usage": [],
            "cost_usd_mtd": Decimal(0),
            "ai_override": ai_override,
        }
        if tenant.status == TenantStatus.DELETED.value:
            return OpsWorkspaceDetail(**base, **extra)
        async with tenant_session(_ctx(tenant.id), self._sessions) as db:
            repo = OpsWorkspaceRepository(db)
            sub = await WorkspaceSubscriptionRepository(db).get_mine()
            base["plan_code"] = sub.plan_code if sub is not None else None
            account = await repo.credit_account()
            if account is not None:
                low_ratio = (await load_effective_policy(db)).low_ratio
                base["credit_state"] = credit_state(
                    account.balance, account.cycle_credited, low_ratio
                )
                base["credits_balance"] = account.balance
                extra["credits_cycle_started_at"] = account.cycle_started_at
                extra["credits_cycle_credited"] = account.cycle_credited
                extra["credits_used_cycle"] = await AICreditOpsRepository(db).used_since(
                    account.cycle_started_at
                )
            extra["open_credit_request_reference"] = await repo.open_request_reference()
            people = await repo.members()
            active = await repo.last_active(now - ACTIVE_WINDOW)
            base["members"] = sum(
                1 for m, _u in people if m.status == MembershipStatus.ACTIVE.value
            )
            extra["members_list"] = [
                OpsMemberRead(
                    user_id=u.id,
                    full_name=u.full_name,
                    email=u.email,
                    role=Role(m.role),
                    status=m.status,
                    joined_at=m.created_at,
                    last_active_at=active.get(u.id),
                )
                for m, u in people
            ]
            start, end = period_bounds(period, tenant.timezone)
            spent = await repo.credits_by_meter(start, end)
            usage = await AIUsageRepository(db).monthly(period)
            extra["cost_usd_mtd"] = sum((r.cost_usd for r in usage), Decimal(0))
            extra["usage"] = [
                OpsUsageLine(
                    meter=Meter(r.meter),
                    quantity=r.quantity,
                    credits=spent.get(r.meter, Decimal(0)),
                )
                for r in usage
                if r.quantity > 0 or r.events > 0
            ]
        return OpsWorkspaceDetail(**base, **extra)

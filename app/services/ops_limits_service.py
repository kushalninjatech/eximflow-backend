"""Usage limits for platform operators (#717, ADR 0763): the platform defaults and one
workspace's overrides, for the nine AI meters (monthly) and seats.

Owner decision (2026-12-09): no cap by default, never block by default. A cap's mode is
`alert_only` (default once set) or `pause`. The platform default is one `platform_settings` row
(key `usage_limits`), written with its `ops_audit` row in one `system_session`. A workspace
override is written in the workspace's own `tenant_session` (as the system) together with the
tenant audit row, the `usage_limits.changed` event and the `ops_audit` row, so all commit or roll
back together. The platform workspace and deleted workspaces are never targets.
"""

from __future__ import annotations

import uuid
from decimal import Decimal

from app.core import clock, copy
from app.core.ai_usage import (
    METERS,
    AllowanceBehaviour,
    AllowanceStatus,
    Meter,
    allowance_status,
    format_period,
    is_paused,
    period_of,
)
from app.core.constants import ActorType, AuditAction, TenantStatus
from app.core.exceptions import NotFoundError
from app.core.logging import get_logger
from app.core.platform_ops_constants import (
    PLATFORM_TENANT_ID,
    WORKSPACE_NOT_FOUND_CODE,
    OpsAuditAction,
    OpsAuditTarget,
)
from app.core.tenancy import TenantContext
from app.core.usage_limits import (
    LIMIT_KEYS,
    SEATS,
    USAGE_LIMITS_KEY,
    LimitMode,
    UsageLimit,
    allowance_behaviour,
    defaults_to_setting,
    limit_to_dict,
)
from app.db.session import DbSession, SessionMaker, system_session, tenant_session
from app.models.tenant import Tenant
from app.repositories.activity import AuditRepository, EventRepository
from app.repositories.ai_usage import AIUsageRepository
from app.repositories.identity import TenantRepository
from app.repositories.invitation import InvitationRepository
from app.repositories.ops_workspaces import OpsWorkspaceRepository
from app.repositories.platform_ops import PlatformOpsRepository
from app.repositories.platform_settings import PlatformSettingsRepository
from app.repositories.usage_limits import UsageLimitRepository, effective_allowances
from app.schemas.ops_limits import (
    OpsLimitDefaultRead,
    OpsLimitDefaultsRead,
    OpsLimitDefaultsUpdate,
    OpsLimitRead,
    OpsLimitsRead,
    OpsLimitsWrite,
)
from app.schemas.platform_ops import Operator
from app.services.platform_ops_service import PlatformOpsService

log = get_logger("ops_limits")

SUBJECT = "workspace_usage_limit"
# Limits and usage read back at the column's scale (Numeric(18, 4)), wherever they come from.
_SCALE = Decimal("0.0001")


def _scaled(value: Decimal | None) -> Decimal | None:
    return value.quantize(_SCALE) if value is not None else None


CHANGED_EVENT = "usage_limits.changed"
OPERATOR_LABEL = "operator"
UNIT_SEATS = "member"


def _unit(key: str) -> str:
    return UNIT_SEATS if key == SEATS else METERS[Meter(key)].unit.value


def _ctx(tenant_id: uuid.UUID, operator: Operator) -> TenantContext:
    return TenantContext(
        tenant_id=tenant_id, actor_type=ActorType.SYSTEM, request_id=operator.request_id
    )


def _not_found() -> NotFoundError:
    return NotFoundError(
        copy.USAGE_LIMITS["workspace_not_found"], details={"code": WORKSPACE_NOT_FOUND_CODE}
    )


class OpsLimitsService:
    """`/ops/v1` usage limits, one instance per request."""

    def __init__(self, sessions: SessionMaker, operator: Operator) -> None:
        self._sessions = sessions
        self._operator = operator

    # ------------------------------------------------------------ platform defaults

    async def get_defaults(self) -> OpsLimitDefaultsRead:
        async with system_session(self._sessions) as s:
            return await self._defaults_read(s)

    @staticmethod
    async def _defaults_read(db: DbSession) -> OpsLimitDefaultsRead:
        repo = UsageLimitRepository(db)
        defaults = await repo.defaults()
        saved = await PlatformSettingsRepository(db).get(USAGE_LIMITS_KEY)
        return OpsLimitDefaultsRead(
            limits=[
                OpsLimitDefaultRead(
                    key=key,
                    unit=_unit(key),
                    limit=_scaled((item := defaults.get(key, UsageLimit(None))).limit),
                    mode=item.mode,
                )
                for key in LIMIT_KEYS
            ],
            is_default=saved is None,
        )

    async def set_defaults(self, body: OpsLimitDefaultsUpdate) -> OpsLimitDefaultsRead:
        """Replace the platform defaults: a key not listed (or listed without a limit) is
        unlimited."""
        after: dict[str, UsageLimit] = {
            x.key: x.value() for x in body.limits if x.limit is not None
        }
        async with system_session(self._sessions) as s:
            before = await UsageLimitRepository(s).defaults()
            await PlatformSettingsRepository(s).set(
                USAGE_LIMITS_KEY, defaults_to_setting(after), self._operator.user_id
            )
            await PlatformOpsService.audit(
                PlatformOpsRepository(s),
                actor=self._operator,
                action=OpsAuditAction.USAGE_LIMITS_DEFAULTS_CHANGED,
                target_type=OpsAuditTarget.PLATFORM_SETTING,
                target_id=USAGE_LIMITS_KEY,
                details={
                    "before": defaults_to_setting(before),
                    "after": defaults_to_setting(after),
                    "reason": body.reason,
                },
            )
            log.info("usage_limit_defaults_changed")
            return await self._defaults_read(s)

    # ------------------------------------------------------------ one workspace

    async def _target(self, tenant_id: uuid.UUID) -> Tenant:
        async with system_session(self._sessions) as s:
            tenant = await TenantRepository(s).get(tenant_id)
            if (
                tenant is None
                or tenant.is_platform
                or tenant.id == PLATFORM_TENANT_ID
                or tenant.status == TenantStatus.DELETED.value
            ):
                raise _not_found()
            s.expunge(tenant)
            return tenant

    @staticmethod
    async def _read(db: DbSession, tenant: Tenant) -> OpsLimitsRead:
        """What enforcement uses (`resolve_allowance`): override, plan, platform default."""
        repo = UsageLimitRepository(db)
        usage = AIUsageRepository(db)
        seats = (await repo.effective())[SEATS]
        meters = await effective_allowances(repo, await usage.allowances())
        overrides = await repo.overrides()
        now = clock.now()
        period = period_of(now, tenant.timezone)
        used: dict[str, Decimal] = {r.meter: r.quantity for r in await usage.monthly(period)}
        # Seats in use = active members plus live invitations, as the invite check counts them.
        used[SEATS] = Decimal(
            await OpsWorkspaceRepository(db).active_member_count()
            + await InvitationRepository(db).count_open(now)
        )
        lines: list[OpsLimitRead] = []
        for key in LIMIT_KEYS:
            if key == SEATS:
                limit, mode, source = seats.limit.limit, seats.limit.mode, seats.source
            else:
                m = meters[Meter(key)]
                limit = m.included
                mode = (
                    LimitMode.PAUSE
                    if m.behaviour is AllowanceBehaviour.PAUSE and limit is not None
                    else LimitMode.ALERT_ONLY
                )
                source = (
                    "plan"
                    if m.source == "plan"
                    else ("workspace" if m.source == "workspace" else "platform")
                )
            amount = used.get(key, Decimal(0))
            lines.append(
                OpsLimitRead(
                    key=key,
                    unit=_unit(key),
                    limit=_scaled(limit),
                    mode=mode,
                    source=source,
                    used=amount.quantize(_SCALE),
                    paused=is_paused(amount, limit, allowance_behaviour(mode)),
                    overridden=key in overrides,
                )
            )
        return OpsLimitsRead(period=format_period(period), limits=lines)

    async def get_workspace(self, tenant_id: uuid.UUID) -> OpsLimitsRead:
        tenant = await self._target(tenant_id)
        async with tenant_session(_ctx(tenant_id, self._operator), self._sessions) as db:
            return await self._read(db, tenant)

    async def set_workspace(self, tenant_id: uuid.UUID, body: OpsLimitsWrite) -> OpsLimitsRead:
        """Set, replace or remove (`inherit`) the overrides listed; keys not listed are left as
        they are. All changes, their audit rows and the event commit together."""
        tenant = await self._target(tenant_id)
        ctx = _ctx(tenant_id, self._operator)
        async with tenant_session(ctx, self._sessions) as db:
            repo = UsageLimitRepository(db)
            for item in body.limits:
                before_row = (await repo.overrides(lock=True)).get(item.key)
                before = (
                    UsageLimit(before_row.limit_value, LimitMode(before_row.mode))
                    if before_row is not None
                    else None
                )
                if item.inherit:
                    if before_row is None:
                        continue  # nothing to clear
                    row_id = before_row.id
                    await repo.delete(item.key)
                    after = None
                else:
                    after = item.value()
                    row_id = (
                        await repo.upsert(
                            tenant_id, item.key, after, body.reason, self._operator.user_id
                        )
                    ).id
                await self._record(db, ctx, row_id, item.key, before, after, body.reason)
                if item.key != SEATS:
                    await self._re_arm(db, tenant, Meter(item.key))
            log.info("usage_limits_set")
            return await self._read(db, tenant)

    @staticmethod
    async def _re_arm(db: DbSession, tenant: Tenant, meter: Meter) -> None:
        """A changed cap re-arms this month's 80% and 100% notices, as `set_allowance` does."""
        usage = AIUsageRepository(db)
        current = await usage.monthly_row(period_of(clock.now(), tenant.timezone), meter)
        if current is None:
            return
        repo = UsageLimitRepository(db)
        included = (await effective_allowances(repo, await usage.allowances()))[meter].included
        status = allowance_status(current.quantity, included)
        if status in (AllowanceStatus.NO_ALLOWANCE, AllowanceStatus.WITHIN):
            current.warned_at = None
        if status is not AllowanceStatus.EXHAUSTED:
            current.exhausted_at = None
        await usage.flush()

    async def _record(
        self,
        db: DbSession,
        ctx: TenantContext,
        row_id: uuid.UUID,
        key: str,
        before: UsageLimit | None,
        after: UsageLimit | None,
        reason: str,
    ) -> None:
        """Tenant audit row, `usage_limits.changed` and `ops_audit`, in `db`'s transaction."""
        old, new = limit_to_dict(before), limit_to_dict(after)
        cleared = after is None
        await AuditRepository(db).record(
            ctx,
            action=AuditAction.DELETE
            if cleared
            else (AuditAction.CREATE if before is None else AuditAction.UPDATE),
            subject_type=SUBJECT,
            subject_id=row_id,
            summary=copy.USAGE_LIMITS["audit_cleared" if cleared else "audit_set"].format(key=key),
            changes={"key": key, "before": old, "after": new, "by": OPERATOR_LABEL},
        )
        await EventRepository(db).append(
            ctx,
            type=CHANGED_EVENT,
            subject_type=SUBJECT,
            subject_id=row_id,
            payload={"key": key, "cleared": cleared},
        )
        await PlatformOpsService.audit(
            PlatformOpsRepository(db),
            actor=self._operator,
            action=OpsAuditAction.WORKSPACE_LIMIT_CLEARED
            if cleared
            else OpsAuditAction.WORKSPACE_LIMIT_SET,
            target_type=OpsAuditTarget.WORKSPACE,
            target_id=str(ctx.tenant_id),
            details={"key": key, "before": old, "after": new, "reason": reason},
        )

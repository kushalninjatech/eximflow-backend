"""The AI credit policy (#741, ADR 0760): reading the effective policy, and the `/ops/v1`
operator side (platform defaults, per-workspace overrides, adding a rate-card row).

`load_effective_policy(session)` works in any tenant session: the platform default from
`platform_settings` (global, readable) and this workspace's override (RLS). Two indexed reads, no
locks: the ledger calls it after taking the account lock (ADR 0702's lock order is unchanged).

Operator writes run as the app role. The platform default and rate rows are written in one
`system_session` with their `ops_audit` row; an override in the target workspace's own
`tenant_session` (as the system), with the tenant audit row, the `ai_credits.policy_changed`
event and the `ops_audit` row, so all commit or roll back together. The platform workspace and
deleted workspaces are never targets.
"""

from __future__ import annotations

import uuid
from datetime import datetime, timedelta
from typing import Any

from app.core import clock, copy
from app.core.ai_credit_policy import (
    CREDIT_POLICY_KEY,
    POLICY_FIELDS,
    AtZeroMode,
    CreditPolicy,
    CreditPolicyOverride,
    effective_policy,
    override_to_dict,
    policy_from_setting,
    policy_sources,
    policy_to_setting,
)
from app.core.constants import ActorType, AuditAction, TenantStatus
from app.core.exceptions import (
    ConflictError,
    NotFoundError,
    PreconditionFailedError,
    UnprocessableError,
)
from app.core.http import ensure_version
from app.core.logging import get_logger
from app.core.platform_ops_constants import (
    PLATFORM_TENANT_ID,
    WORKSPACE_NOT_FOUND_CODE,
    OpsAuditAction,
    OpsAuditTarget,
)
from app.core.tenancy import TenantContext
from app.db.session import DbSession, SessionMaker, system_session, tenant_session
from app.models.ai_credit_policy import AICreditPolicyOverride
from app.repositories.activity import AuditRepository, EventRepository
from app.repositories.ai_credit_ops import AICreditOpsRepository
from app.repositories.ai_credit_policy import (
    AICreditPolicyRepository,
    DuplicateRateError,
    OverrideExistsError,
    RetroactiveRateError,
)
from app.repositories.ai_credits import AICreditRepository
from app.repositories.identity import TenantRepository
from app.repositories.platform_ops import PlatformOpsRepository
from app.repositories.platform_settings import PlatformSettingsRepository
from app.schemas.ai_credit_policy_ops import (
    CreditPolicyOverrideRead,
    CreditPolicyRead,
    OpsCreditPolicyDefaultsRead,
    OpsCreditPolicyDefaultsUpdate,
    OpsCreditPolicyOverrideUpdate,
    OpsCreditRateCreate,
    OpsCreditRateRead,
    OpsWorkspaceCreditPolicyRead,
    OpsWorkspaceRef,
)
from app.schemas.platform_ops import Operator
from app.services.platform_ops_service import PlatformOpsService

log = get_logger("ai_credit_policy")

SUBJECT = "ai_credit_policy_override"
POLICY_CHANGED_EVENT = "ai_credits.policy_changed"
OPERATOR_LABEL = "operator"
OVERRIDE_NOT_FOUND_CODE = "credit_policy_override_not_found"
RATE_EXISTS_CODE = "credit_rate_exists"
RATE_IN_PAST_CODE = "credit_rate_in_past"
RATE_TOO_FAR_CODE = "credit_rate_too_far_ahead"
# Clock skew allowed for "now" (the database trigger allows the same minute).
RATE_PAST_GRACE = timedelta(seconds=60)
RATE_MAX_AHEAD_DAYS = 366


def override_of(row: AICreditPolicyOverride | None) -> CreditPolicyOverride | None:
    if row is None:
        return None
    return CreditPolicyOverride(
        monthly_grant=row.monthly_grant,
        rollover=row.rollover,
        at_zero=AtZeroMode(row.at_zero) if row.at_zero is not None else None,
        runaway_multiple=row.runaway_multiple,
        low_ratio=row.low_ratio,
    )


async def load_defaults(session: DbSession) -> CreditPolicy:
    """The platform default (no row = the code defaults)."""
    return policy_from_setting(
        await PlatformSettingsRepository(session).get_json(CREDIT_POLICY_KEY)
    )


async def load_effective_policy(session: DbSession) -> CreditPolicy:
    """This workspace's effective credit policy (inside its tenant session)."""
    defaults = await load_defaults(session)
    row = await AICreditPolicyRepository(session).override()
    return effective_policy(defaults, override_of(row))


def workspace_not_found() -> NotFoundError:
    return NotFoundError(
        copy.AI_CREDIT_POLICY["workspace_not_found"], details={"code": WORKSPACE_NOT_FOUND_CODE}
    )


def _ctx(tenant_id: uuid.UUID, operator: Operator | None) -> TenantContext:
    return TenantContext(
        tenant_id=tenant_id,
        actor_type=ActorType.SYSTEM,
        request_id=operator.request_id if operator else None,
    )


def _iso(at: datetime) -> str:
    return at.isoformat()


class CreditPolicyOpsService:
    """`/ops/v1` credit policy, one instance per request."""

    def __init__(self, sessions: SessionMaker, operator: Operator) -> None:
        self._sessions = sessions
        self._operator = operator

    # ------------------------------------------------------------ platform defaults

    async def get_defaults(self) -> OpsCreditPolicyDefaultsRead:
        async with system_session(self._sessions) as s:
            return await self._defaults_read(s)

    @staticmethod
    async def _defaults_read(db: DbSession) -> OpsCreditPolicyDefaultsRead:
        row = await PlatformSettingsRepository(db).get(CREDIT_POLICY_KEY)
        value = row.value if row is not None and isinstance(row.value, dict) else None
        email = None
        if row is not None and row.updated_by is not None:
            email = (await AICreditOpsRepository(db).emails([row.updated_by])).get(row.updated_by)
        return OpsCreditPolicyDefaultsRead(
            policy=CreditPolicyRead.of(policy_from_setting(value)),
            is_default=row is None,
            updated_at=row.updated_at if row is not None else None,
            updated_by_email=email,
        )

    async def set_defaults(
        self, body: OpsCreditPolicyDefaultsUpdate
    ) -> OpsCreditPolicyDefaultsRead:
        after = body.policy()
        async with system_session(self._sessions) as s:
            before = await load_defaults(s)
            await PlatformSettingsRepository(s).set(
                CREDIT_POLICY_KEY, policy_to_setting(after), self._operator.user_id
            )
            await PlatformOpsService.audit(
                PlatformOpsRepository(s),
                actor=self._operator,
                action=OpsAuditAction.CREDIT_POLICY_DEFAULTS_CHANGED,
                target_type=OpsAuditTarget.PLATFORM_SETTING,
                target_id=CREDIT_POLICY_KEY,
                details={"before": policy_to_setting(before), "after": policy_to_setting(after)},
            )
            log.info("credit_policy_defaults_changed")
            return await self._defaults_read(s)

    # ------------------------------------------------------------ workspace overrides

    async def _target(self, tenant_id: uuid.UUID) -> OpsWorkspaceRef:
        """A workspace an operator may act on: it exists, is not the platform workspace and is
        not deleted."""
        async with system_session(self._sessions) as s:
            tenant = await TenantRepository(s).get(tenant_id)
            if (
                tenant is None
                or tenant.is_platform
                or tenant.id == PLATFORM_TENANT_ID
                or tenant.status == TenantStatus.DELETED.value
            ):
                raise workspace_not_found()
            return OpsWorkspaceRef(
                tenant_id=tenant.id, name=tenant.name, slug=tenant.slug, country=tenant.country
            )

    @staticmethod
    async def _workspace_read(
        db: DbSession, workspace: OpsWorkspaceRef, row: AICreditPolicyOverride | None
    ) -> OpsWorkspaceCreditPolicyRead:
        override = override_of(row)
        effective = effective_policy(await load_defaults(db), override)
        email = None
        if row is not None and row.updated_by is not None:
            email = (await AICreditOpsRepository(db).emails([row.updated_by])).get(row.updated_by)
        return OpsWorkspaceCreditPolicyRead(
            workspace=workspace,
            override=CreditPolicyOverrideRead.of(override, row.note)
            if override is not None and row is not None
            else None,
            effective=CreditPolicyRead.of(effective),
            sources=dict(policy_sources(override)),
            version=row.version if row is not None else 0,
            updated_at=row.updated_at if row is not None else None,
            updated_by_email=email,
        )

    async def get_workspace(self, tenant_id: uuid.UUID) -> OpsWorkspaceCreditPolicyRead:
        workspace = await self._target(tenant_id)
        async with tenant_session(_ctx(tenant_id, self._operator), self._sessions) as db:
            row = await AICreditPolicyRepository(db).override()
            return await self._workspace_read(db, workspace, row)

    async def _record(
        self,
        db: DbSession,
        ctx: TenantContext,
        *,
        row_id: uuid.UUID,
        before: CreditPolicyOverride | None,
        after: CreditPolicyOverride | None,
        note: str | None,
    ) -> None:
        """Tenant audit row + `ai_credits.policy_changed` + `ops_audit`, in `db`'s transaction."""
        old = override_to_dict(before) if before is not None else None
        new = override_to_dict(after) if after is not None else None
        empty = dict.fromkeys(POLICY_FIELDS)
        changed = [f for f in POLICY_FIELDS if (old or empty)[f] != (new or empty)[f]]
        cleared = after is None
        await AuditRepository(db).record(
            ctx,
            action=AuditAction.DELETE
            if cleared
            else (AuditAction.CREATE if before is None else AuditAction.UPDATE),
            subject_type=SUBJECT,
            subject_id=row_id,
            summary=copy.AI_CREDIT_POLICY[
                "audit_override_cleared" if cleared else "audit_override_set"
            ],
            changes={"before": old, "after": new, "by": OPERATOR_LABEL},
        )
        await EventRepository(db).append(
            ctx,
            type=POLICY_CHANGED_EVENT,
            subject_type=SUBJECT,
            subject_id=row_id,
            payload={"fields": changed, "cleared": cleared},
        )
        details: dict[str, Any] = {"before": old, "after": new, "note": note}
        await PlatformOpsService.audit(
            PlatformOpsRepository(db),
            actor=self._operator,
            action=OpsAuditAction.CREDIT_POLICY_OVERRIDE_CLEARED
            if cleared
            else OpsAuditAction.CREDIT_POLICY_OVERRIDE_SET,
            target_type=OpsAuditTarget.WORKSPACE,
            target_id=str(ctx.tenant_id),
            details=details,
        )

    async def set_workspace(
        self,
        tenant_id: uuid.UUID,
        body: OpsCreditPolicyOverrideUpdate,
        expected_version: int,
    ) -> OpsWorkspaceCreditPolicyRead:
        """Create (`If-Match: W/"0"`) or replace the override; every field is replaced."""
        workspace = await self._target(tenant_id)
        ctx = _ctx(tenant_id, self._operator)
        wanted = body.override()
        async with tenant_session(ctx, self._sessions) as db:
            repo = AICreditPolicyRepository(db)
            row = await repo.override(lock=True)
            current = row.version if row is not None else 0
            ensure_version(expected_version, current)
            before = override_of(row)
            if row is None:
                row = AICreditPolicyOverride(tenant_id=tenant_id)
            row.monthly_grant = wanted.monthly_grant
            row.rollover = wanted.rollover
            row.at_zero = wanted.at_zero.value if wanted.at_zero is not None else None
            row.runaway_multiple = wanted.runaway_multiple
            row.low_ratio = wanted.low_ratio
            row.note = body.note
            row.updated_by = self._operator.user_id
            if before is not None:
                row.version += 1
            try:
                row = await repo.upsert(row)
            except OverrideExistsError as exc:
                # A concurrent operator created it first: this request's `W/"0"` is stale.
                raise PreconditionFailedError(
                    "Someone changed this record after you loaded it. Reload and try again.",
                    details={"current_version": 1},
                ) from exc
            await self._record(db, ctx, row_id=row.id, before=before, after=wanted, note=body.note)
            log.info("credit_policy_override_set")
            await db.refresh(row)
            return await self._workspace_read(db, workspace, row)

    async def clear_workspace(
        self, tenant_id: uuid.UUID, expected_version: int
    ) -> OpsWorkspaceCreditPolicyRead:
        """Remove the override: the workspace inherits every platform default again."""
        workspace = await self._target(tenant_id)
        ctx = _ctx(tenant_id, self._operator)
        async with tenant_session(ctx, self._sessions) as db:
            repo = AICreditPolicyRepository(db)
            row = await repo.override(lock=True)
            if row is None:
                raise NotFoundError(
                    copy.AI_CREDIT_POLICY["override_not_found"],
                    details={"code": OVERRIDE_NOT_FOUND_CODE},
                )
            ensure_version(expected_version, row.version)
            before, row_id, note = override_of(row), row.id, row.note
            await repo.delete()
            await self._record(db, ctx, row_id=row_id, before=before, after=None, note=note)
            log.info("credit_policy_override_cleared")
            return await self._workspace_read(db, workspace, None)

    # ------------------------------------------------------------ the rate card

    async def add_rate(self, body: OpsCreditRateCreate) -> OpsCreditRateRead:
        """A new platform-wide rate for one meter from now or later; past debits never change."""
        now = clock.now()
        effective_from = body.effective_from or now
        if effective_from < now - RATE_PAST_GRACE:
            raise UnprocessableError(
                copy.AI_CREDIT_POLICY["rate_in_past"], details={"code": RATE_IN_PAST_CODE}
            )
        if effective_from > now + timedelta(days=RATE_MAX_AHEAD_DAYS):
            raise UnprocessableError(
                copy.AI_CREDIT_POLICY["rate_too_far_ahead"].format(days=RATE_MAX_AHEAD_DAYS),
                details={"code": RATE_TOO_FAR_CODE},
            )
        async with system_session(self._sessions) as s:
            previous = await AICreditRepository(s).rate_at(body.meter, effective_from)
            try:
                row = await AICreditPolicyRepository(s).add_rate(
                    body.meter, body.credits_per_unit, effective_from, body.note
                )
            except DuplicateRateError as exc:
                raise ConflictError(
                    copy.AI_CREDIT_POLICY["rate_exists"].format(
                        meter=body.meter.value, effective_from=_iso(effective_from)
                    ),
                    details={"code": RATE_EXISTS_CODE},
                ) from exc
            except RetroactiveRateError as exc:
                raise UnprocessableError(
                    copy.AI_CREDIT_POLICY["rate_in_past"], details={"code": RATE_IN_PAST_CODE}
                ) from exc
            await PlatformOpsService.audit(
                PlatformOpsRepository(s),
                actor=self._operator,
                action=OpsAuditAction.CREDIT_RATE_ADDED,
                target_type=OpsAuditTarget.CREDIT_RATE,
                target_id=body.meter.value,
                details={
                    "credits_per_unit": format(row.credits_per_unit.normalize(), "f"),
                    "effective_from": _iso(row.effective_from),
                    "previous_rate": format(previous.normalize(), "f")
                    if previous is not None
                    else None,
                    "note": body.note,
                },
            )
            log.info("credit_rate_added", meter=body.meter.value)
            return OpsCreditRateRead.model_validate(row)

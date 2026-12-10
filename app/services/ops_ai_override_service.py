"""The platform AI override of one workspace (#716, ADR 0706): operators turn all AI, or chosen
AI features, off for one workspace, above its own AI settings (reason `platform_override`).

Stored in the global `ops_workspace_ai_overrides` (one row per workspace, no row = no override).
A write runs in the target workspace's own `tenant_session` (as the system) together with the
tenant audit row, the `workspace.ai_override_changed` event and the `ops_audit` row, so all commit
or roll back together and the workspace's audit log shows when EximFlow changed it. `mode none`
deletes the row (nothing is written when there is none). The platform workspace, unknown and
deleted workspaces are never targets (404 `workspace_not_found`).
"""

from __future__ import annotations

import uuid

from app.core import copy
from app.core.constants import ActorType, AuditAction, TenantStatus
from app.core.logging import get_logger
from app.core.platform_ops_constants import (
    PLATFORM_TENANT_ID,
    OpsAuditAction,
    OpsAuditTarget,
)
from app.core.tenancy import TenantContext
from app.db.session import DbSession, SessionMaker, system_session, tenant_session
from app.models.ops_ai_override import OpsWorkspaceAIOverride
from app.repositories.activity import AuditRepository, EventRepository
from app.repositories.identity import TenantRepository
from app.repositories.ops_ai_override import OpsAIOverrideRepository
from app.repositories.platform_ops import PlatformOpsRepository
from app.schemas.ops_ai_override import NO_OVERRIDE, OpsAIOverrideRead, OpsAIOverrideWrite
from app.schemas.platform_ops import Operator
from app.services.ai_credit_ops_service import workspace_not_found
from app.services.platform_ops_service import PlatformOpsService

log = get_logger("ops_ai_override")

SUBJECT = "ai_override"
CHANGED_EVENT = "workspace.ai_override_changed"
OPERATOR_LABEL = "operator"


def override_read(row: OpsWorkspaceAIOverride | None, email: str | None) -> OpsAIOverrideRead:
    if row is None:
        return NO_OVERRIDE
    return OpsAIOverrideRead.model_validate(
        {
            "mode": "all_off" if row.all_off else "features_off",
            "features": [] if row.all_off else list(row.features_off),
            "reason": row.reason,
            "set_at": row.set_at,
            "set_by_email": email,
        }
    )


async def read_override(db: DbSession, workspace_id: uuid.UUID) -> OpsAIOverrideRead:
    """The current override of `workspace_id` (any session: the table is global)."""
    found = await OpsAIOverrideRepository(db).with_setter_email(workspace_id)
    return override_read(*found) if found is not None else NO_OVERRIDE


def _state(read: OpsAIOverrideRead) -> dict[str, object]:
    return {"mode": read.mode, "features": [f.value for f in read.features]}


class OpsAIOverrideService:
    """`/ops/v1` AI override, one instance per request."""

    def __init__(self, sessions: SessionMaker, operator: Operator) -> None:
        self._sessions = sessions
        self._operator = operator

    async def _ensure_target(self, tenant_id: uuid.UUID) -> None:
        async with system_session(self._sessions) as s:
            tenant = await TenantRepository(s).get(tenant_id)
            if (
                tenant is None
                or tenant.is_platform
                or tenant.id == PLATFORM_TENANT_ID
                or tenant.status == TenantStatus.DELETED.value
            ):
                raise workspace_not_found()

    async def get(self, tenant_id: uuid.UUID) -> OpsAIOverrideRead:
        await self._ensure_target(tenant_id)
        async with system_session(self._sessions) as s:
            return await read_override(s, tenant_id)

    async def put(self, tenant_id: uuid.UUID, body: OpsAIOverrideWrite) -> OpsAIOverrideRead:
        """Set (`all_off`, `features_off`) or clear (`none`) the override; audited."""
        await self._ensure_target(tenant_id)
        ctx = TenantContext(
            tenant_id=tenant_id, actor_type=ActorType.SYSTEM, request_id=self._operator.request_id
        )
        async with tenant_session(ctx, self._sessions) as db:
            repo = OpsAIOverrideRepository(db)
            current = await repo.get(tenant_id, lock=True)
            before = override_read(current, None)
            if body.mode == "none":
                if current is None:
                    return NO_OVERRIDE  # nothing to clear, nothing written
                await repo.delete(tenant_id)
                after = NO_OVERRIDE
            else:
                assert body.reason is not None  # the schema requires it unless `none`
                await repo.upsert(
                    tenant_id,
                    all_off=body.mode == "all_off",
                    features_off=[f.value for f in body.features],
                    reason=body.reason,
                    set_by=self._operator.user_id,
                )
                after = await read_override(db, tenant_id)
            await self._record(db, ctx, before, after, body.reason)
            log.info("ai_override_changed", mode=body.mode)
            return after

    async def _record(
        self,
        db: DbSession,
        ctx: TenantContext,
        before: OpsAIOverrideRead,
        after: OpsAIOverrideRead,
        reason: str | None,
    ) -> None:
        """Tenant audit row, `workspace.ai_override_changed` and `ops_audit`, in `db`'s
        transaction."""
        cleared = after.mode == "none"
        old, new = _state(before), _state(after)
        await AuditRepository(db).record(
            ctx,
            action=AuditAction.DELETE
            if cleared
            else (AuditAction.CREATE if before.mode == "none" else AuditAction.UPDATE),
            subject_type=SUBJECT,
            subject_id=ctx.tenant_id,
            summary=copy.AI_OVERRIDE["audit_cleared" if cleared else "audit_set"],
            changes={"before": old, "after": new, "by": OPERATOR_LABEL},
        )
        await EventRepository(db).append(
            ctx,
            type=CHANGED_EVENT,
            subject_type=SUBJECT,
            subject_id=ctx.tenant_id,
            payload={**new, "cleared": cleared},
        )
        await PlatformOpsService.audit(
            PlatformOpsRepository(db),
            actor=self._operator,
            action=OpsAuditAction.WORKSPACE_AI_OVERRIDE_CLEARED
            if cleared
            else OpsAuditAction.WORKSPACE_AI_OVERRIDE_SET,
            target_type=OpsAuditTarget.WORKSPACE,
            target_id=str(ctx.tenant_id),
            details={"before": old, "after": new, "reason": reason},
        )

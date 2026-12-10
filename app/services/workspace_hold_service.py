"""Platform holds (ADR 0704): EximFlow puts a workspace on hold and lifts it again.

A hold (`tenants.platform_hold`) keeps the members signed in but refuses every tenant route except
`GET /me` and `GET /workspace/access` (`app/api/deps.py` `get_current_user`), refuses the
workspace's API keys and stops its background work (fan-outs, outbox sends, timers but the
data-rights purge). Data is kept; releasing the hold restores everything at once.

`hold` and `release` write the tenant's audit row and domain event in the tenant's own transaction
(system context). The operator's reason and identity are internal: the reason is kept on the tenant
row only, the tenant's audit says "EximFlow" acted, and neither is ever shown to members.
`actor_label` is for the caller's operator audit (`ops_audit`, #713, #715), which is its job.
"""

from __future__ import annotations

import uuid
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from datetime import datetime

from app.core import clock, copy
from app.core.config import get_settings
from app.core.constants import ActorType, AuditAction, TenantStatus
from app.core.exceptions import ConflictError, NotFoundError, PermissionDeniedError
from app.core.logging import get_logger
from app.core.platform_ops_constants import (
    HOLD_ERROR_CODES,
    HOLD_REASON_MAX,
    WORKSPACE_ALREADY_HELD_CODE,
    WORKSPACE_NOT_FOUND_CODE,
    WORKSPACE_NOT_HELD_CODE,
    PlatformHold,
)
from app.core.tenancy import TenantContext
from app.db.session import DbSession, SessionMaker, tenant_session
from app.models.tenant import Tenant
from app.repositories.activity import AuditRepository, EventRepository
from app.repositories.identity import TenantRepository
from app.schemas.workspace_access import WorkspaceAccessRead

log = get_logger("workspace_holds")

SUBJECT = "tenant"
HELD_EVENT = "workspace.held"
RELEASED_EVENT = "workspace.released"

InTxn = Callable[[DbSession], Awaitable[None]]


@dataclass(frozen=True)
class HoldState:
    tenant_id: uuid.UUID
    hold: PlatformHold | None
    reason: str | None
    since: datetime | None


def hold_refusal(hold: PlatformHold) -> PermissionDeniedError:
    """The 403 every tenant route (and API key) answers while `hold` is on."""
    return PermissionDeniedError(
        copy.WORKSPACE_HOLD[hold.value]["refused"], details={"code": HOLD_ERROR_CODES[hold]}
    )


def current_hold(tenant: Tenant) -> PlatformHold | None:
    return PlatformHold(tenant.platform_hold) if tenant.platform_hold else None


class WorkspaceHoldService:
    def __init__(self, sessions: SessionMaker) -> None:
        self._sessions = sessions

    async def hold(
        self,
        tenant_id: uuid.UUID,
        hold: PlatformHold,
        *,
        reason: str | None,
        actor_label: str,
        in_txn: InTxn | None = None,
    ) -> HoldState:
        """Put the workspace on `hold`. 404 `workspace_not_found` for an unknown, deleted or the
        platform workspace; 409 `workspace_already_held` when any hold is already on. `in_txn`
        runs in the same transaction after the change: if it raises, the hold is rolled back."""
        ctx = _system(tenant_id)
        async with tenant_session(ctx, self._sessions) as s:
            tenant = await _holdable(TenantRepository(s), tenant_id)
            existing = current_hold(tenant)
            if existing is not None:
                raise ConflictError(
                    copy.WORKSPACE_HOLD_ERRORS["already_held"],
                    details={"code": WORKSPACE_ALREADY_HELD_CODE, "hold": existing.value},
                )
            tenant.platform_hold = hold.value
            tenant.platform_hold_reason = reason[:HOLD_REASON_MAX] if reason else None
            tenant.platform_hold_at = clock.now()
            await s.flush()
            await _record(s, ctx, tenant_id, HELD_EVENT, hold, None, hold)
            if in_txn is not None:
                await in_txn(s)
            state = _state(tenant)
        log.info("workspace_held", tenant_id=str(tenant_id), hold=hold.value, actor=actor_label)
        return state

    async def release(
        self,
        tenant_id: uuid.UUID,
        *,
        expected: PlatformHold,
        note: str | None,
        actor_label: str,
        in_txn: InTxn | None = None,
    ) -> HoldState:
        """Lift the workspace's hold. 409 `workspace_not_held` unless its current hold is
        `expected`. `note` is internal (the caller's operator audit), like the hold's reason.
        `in_txn` runs in the same transaction after the change (see `hold`)."""
        del note  # internal: recorded by the caller in `ops_audit`, never in the tenant's audit
        ctx = _system(tenant_id)
        async with tenant_session(ctx, self._sessions) as s:
            tenant = await _holdable(TenantRepository(s), tenant_id)
            existing = current_hold(tenant)
            if existing is not expected:
                raise ConflictError(
                    copy.WORKSPACE_HOLD_ERRORS["not_held"],
                    details={
                        "code": WORKSPACE_NOT_HELD_CODE,
                        "hold": existing.value if existing is not None else None,
                    },
                )
            tenant.platform_hold = None
            tenant.platform_hold_reason = None
            tenant.platform_hold_at = None
            await s.flush()
            await _record(s, ctx, tenant_id, RELEASED_EVENT, expected, expected, None)
            if in_txn is not None:
                await in_txn(s)
            state = _state(tenant)
        log.info(
            "workspace_released", tenant_id=str(tenant_id), hold=expected.value, actor=actor_label
        )
        return state

    async def switch(
        self,
        tenant_id: uuid.UUID,
        *,
        expected: PlatformHold,
        new: PlatformHold,
        reason: str | None,
        actor_label: str,
    ) -> HoldState:
        """Change the workspace's hold from `expected` to `new` in one step (a sign-up declined:
        `pending_approval` to `declined`). 409 `workspace_not_held` unless its current hold is
        `expected`. Audit and event as `hold` writes them (the reason stays on the tenant row)."""
        ctx = _system(tenant_id)
        async with tenant_session(ctx, self._sessions) as s:
            tenant = await _holdable(TenantRepository(s), tenant_id)
            existing = current_hold(tenant)
            if existing is not expected:
                raise ConflictError(
                    copy.WORKSPACE_HOLD_ERRORS["not_held"],
                    details={
                        "code": WORKSPACE_NOT_HELD_CODE,
                        "hold": existing.value if existing is not None else None,
                    },
                )
            tenant.platform_hold = new.value
            tenant.platform_hold_reason = reason[:HOLD_REASON_MAX] if reason else None
            tenant.platform_hold_at = clock.now()
            await s.flush()
            await _record(s, ctx, tenant_id, HELD_EVENT, new, expected, new)
            state = _state(tenant)
        log.info(
            "workspace_hold_switched",
            tenant_id=str(tenant_id),
            before=expected.value,
            hold=new.value,
            actor=actor_label,
        )
        return state

    async def access(self, tenant_id: uuid.UUID) -> WorkspaceAccessRead:
        """What a member sees (`GET /workspace/access`): the hold's copy, never its reason."""
        state = await self.state(tenant_id)
        text = (
            copy.WORKSPACE_HOLD[state.hold.value]
            if state.hold is not None
            else copy.WORKSPACE_HOLD_NONE
        )
        return WorkspaceAccessRead(
            hold=state.hold,
            title=text["title"],
            message=text["message"],
            since=state.since,
            contact_email=get_settings().support_inbox_address,
        )

    async def state(self, tenant_id: uuid.UUID) -> HoldState:
        """The workspace's hold, reason included (operators only: never return it to members)."""
        async with tenant_session(_system(tenant_id), self._sessions) as s:
            tenant = await TenantRepository(s).get(tenant_id)
            if tenant is None or tenant.status == TenantStatus.DELETED.value:
                raise _not_found()
            return _state(tenant)


def _system(tenant_id: uuid.UUID) -> TenantContext:
    return TenantContext(tenant_id=tenant_id, actor_type=ActorType.SYSTEM)


def _not_found() -> NotFoundError:
    return NotFoundError(
        copy.WORKSPACE_HOLD_ERRORS["not_found"], details={"code": WORKSPACE_NOT_FOUND_CODE}
    )


async def _holdable(tenants: TenantRepository, tenant_id: uuid.UUID) -> Tenant:
    """The tenant row, locked; the platform workspace and deleted ones are never held."""
    tenant = await tenants.get_for_update(tenant_id)
    if tenant is None or tenant.is_platform or tenant.status == TenantStatus.DELETED.value:
        raise _not_found()
    return tenant


def _state(tenant: Tenant) -> HoldState:
    return HoldState(
        tenant_id=tenant.id,
        hold=current_hold(tenant),
        reason=tenant.platform_hold_reason,
        since=tenant.platform_hold_at,
    )


async def _record(
    s: DbSession,
    ctx: TenantContext,
    tenant_id: uuid.UUID,
    event: str,
    hold: PlatformHold,
    before: PlatformHold | None,
    after: PlatformHold | None,
) -> None:
    """One tenant audit row and one domain event; the reason never goes in either."""
    line = copy.WORKSPACE_HOLD[hold.value]["held" if event == HELD_EVENT else "released"]
    await AuditRepository(s).record(
        ctx,
        action=AuditAction.UPDATE,
        subject_type=SUBJECT,
        subject_id=tenant_id,
        summary=line,
        changes={
            "platform_hold": {
                "from": before.value if before else None,
                "to": after.value if after else None,
            },
            # Members see EximFlow, never which operator acted (that is in `ops_audit`).
            "by": copy.WORKSPACE_HOLD_ACTOR,
        },
    )
    await EventRepository(s).append(
        ctx,
        type=event,
        subject_type=SUBJECT,
        subject_id=tenant_id,
        payload={"hold": hold.value},
    )

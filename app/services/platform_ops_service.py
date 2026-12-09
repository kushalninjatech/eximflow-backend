"""Platform operators and the platform system workspace (#168, ADR 0269).

A person is a platform operator for a request when (1) the token's active organisation is the
staff organisation (`OPS_STAFF_ORG_ID`), (2) their user is active and has an unrevoked
`platform_operators` row, and (3) their second factor was verified at most
`OPS_STEP_UP_MAX_AGE_MINUTES` ago (Clerk's `fva` age). Checks run in that order; every refusal
before (3) is 403 `operator_only`, so a non-operator learns nothing about step-up. An unset or
blank staff organisation closes `/ops` for everyone.

Operator actions (writes) are audited in `ops_audit` in the same transaction as the change;
reads are not. Refusals are logged (`ops_access_refused`, reason and organisation, never the
token). Platform-level AI runs use `platform_context()`.
"""

from __future__ import annotations

import uuid
from collections.abc import Mapping
from typing import Any

from app.clients.auth.base import Principal
from app.core import clock, copy
from app.core.config import Settings
from app.core.constants import ActorType
from app.core.exceptions import (
    ConflictError,
    NotFoundError,
    PermissionDeniedError,
    UnauthorizedError,
)
from app.core.logging import get_logger
from app.core.platform_ops_constants import (
    CLI_ACTOR_LABEL,
    OPERATOR_ONLY_CODE,
    OPS_STEP_UP_CODE,
    PLATFORM_TENANT_ID,
    OperatorRole,
    OpsAuditAction,
    OpsAuditTarget,
)
from app.core.tenancy import TenantContext
from app.db.session import SessionMaker, system_session
from app.repositories.identity import AuthIdentityRepository, TenantRepository, UserRepository
from app.repositories.platform_ops import DuplicateOperatorError, PlatformOpsRepository
from app.schemas.platform_ops import (
    Operator,
    OperatorGrantRead,
    OpsAuditRead,
    OpsOperatorRead,
)

log = get_logger("platform_ops")


def staff_org_id(settings: Settings) -> str | None:
    """The configured staff organisation, or None when unset or blank (then `/ops` is closed)."""
    value = (settings.ops_staff_org_id or "").strip()
    return value or None


def recent_step_up(principal: Principal, max_age_minutes: int) -> bool:
    """A second factor verified in this session at most `max_age_minutes` ago. A token that
    reports no age (`amr` only) is not recent; neither is a negative age."""
    age = principal.second_factor_age_minutes
    return principal.second_factor_verified and age is not None and 0 <= age <= max_age_minutes


def operator_only() -> PermissionDeniedError:
    return PermissionDeniedError(copy.OPS["operator_only"], details={"code": OPERATOR_ONLY_CODE})


def step_up_required(max_age_minutes: int) -> UnauthorizedError:
    return UnauthorizedError(
        copy.OPS["step_up_required"],
        details={"code": OPS_STEP_UP_CODE, "max_age_minutes": max_age_minutes},
    )


def refuse(reason: str, *, org: str | None) -> PermissionDeniedError:
    log.warning("ops_access_refused", reason=reason, org=org)
    return operator_only()


async def staff_org_workspace(sessions: SessionMaker, settings: Settings) -> uuid.UUID | None:
    """The tenant carrying the staff organisation's id, if one exists (it never should: staff
    organisation webhooks are ignored). Logged as an error-level warning at startup; its tokens
    are refused on `/api/v1` either way (`AuthService.resolve`)."""
    staff = staff_org_id(settings)
    if staff is None:
        return None
    async with system_session(sessions) as s:
        tenant = await TenantRepository(s).get_by_external_org_id(staff)
        found = tenant.id if tenant is not None else None
    if found is not None:
        log.warning("staff_org_is_a_workspace", org=staff, tenant_id=str(found))
    return found


class PlatformOpsService:
    def __init__(self, sessions: SessionMaker, settings: Settings) -> None:
        self._sessions = sessions
        self._settings = settings

    # ---------------------------------------------------------------- access

    async def resolve_operator(
        self, principal: Principal, *, request_id: str | None = None
    ) -> Operator:
        """The operator behind a verified token, or 403 `operator_only` / 401
        `step_up_required` (§2 decision 2, steps 2 to 4)."""
        org = principal.org_external_id
        staff = staff_org_id(self._settings)
        if staff is None:
            raise refuse("staff_org_unset", org=org)
        if org != staff:
            raise refuse("not_staff_org", org=org)
        async with system_session(self._sessions) as s:
            identity = await AuthIdentityRepository(s).find(principal.provider, principal.subject)
            user = await UserRepository(s).get(identity.user_id) if identity else None
            if user is None or not user.is_active:
                raise refuse("unknown_or_inactive_user", org=org)
            row = await PlatformOpsRepository(s).active_operator(user.id)
            if row is None:
                raise refuse("not_an_operator", org=org)
            email, full_name, role, added_at = user.email, user.full_name, row.role, row.added_at
            user_id = user.id
        max_age = self._settings.ops_step_up_max_age_minutes
        if not recent_step_up(principal, max_age):
            log.warning("ops_access_refused", reason="step_up_required", org=org)
            raise step_up_required(max_age)
        age = principal.second_factor_age_minutes
        assert age is not None  # recent_step_up checked it
        return Operator(
            user_id=user_id,
            email=email,
            full_name=full_name,
            role=OperatorRole(role),
            added_at=added_at,
            step_up_age_minutes=age,
            request_id=request_id,
        )

    def me(self, operator: Operator) -> OpsOperatorRead:
        return OpsOperatorRead(
            user_id=operator.user_id,
            email=operator.email,
            full_name=operator.full_name,
            role=operator.role,
            added_at=operator.added_at,
            step_up_age_minutes=operator.step_up_age_minutes,
        )

    # ---------------------------------------------------------------- operator management

    async def grant(
        self,
        email: str,
        role: OperatorRole,
        *,
        note: str | None = None,
        actor: Operator | None = None,
        request_id: str | None = None,
    ) -> OperatorGrantRead:
        """Add an operator. NotFoundError when no user has this email (they must sign in once);
        ConflictError when they already are an active operator (nothing is written)."""
        async with system_session(self._sessions) as s:
            user = await UserRepository(s).get_by_email(email)
            if user is None:
                raise NotFoundError(copy.OPS["no_such_user"])
            repo = PlatformOpsRepository(s)
            if await repo.active_operator_for_update(user.id) is not None:
                raise ConflictError(copy.OPS["already_operator"])
            try:
                row = await repo.grant(
                    user_id=user.id,
                    role=role.value,
                    added_by=actor.user_id if actor else None,
                    note=note,
                )
            except DuplicateOperatorError as exc:  # a concurrent grant won; nothing is written
                raise ConflictError(copy.OPS["already_operator"]) from exc
            await self.audit(
                repo,
                actor=actor,
                action=OpsAuditAction.OPERATOR_GRANTED,
                target_type=OpsAuditTarget.USER,
                target_id=str(user.id),
                details={"role": role.value},
                request_id=request_id,
            )
            return OperatorGrantRead(
                user_id=user.id,
                email=user.email,
                full_name=user.full_name,
                role=OperatorRole(row.role),
                added_at=row.added_at,
                revoked_at=row.revoked_at,
                note=row.note,
            )

    async def revoke(
        self, email: str, *, actor: Operator | None = None, request_id: str | None = None
    ) -> OperatorGrantRead:
        """Revoke an operator. NotFoundError when no user has this email; ConflictError when they
        are not an active operator (nothing is written)."""
        async with system_session(self._sessions) as s:
            user = await UserRepository(s).get_by_email(email)
            if user is None:
                raise NotFoundError(copy.OPS["no_such_user"])
            repo = PlatformOpsRepository(s)
            row = await repo.active_operator_for_update(user.id)
            if row is None:
                raise ConflictError(copy.OPS["not_an_operator"])
            await repo.revoke(row, revoked_by=actor.user_id if actor else None, at=clock.now())
            await self.audit(
                repo,
                actor=actor,
                action=OpsAuditAction.OPERATOR_REVOKED,
                target_type=OpsAuditTarget.USER,
                target_id=str(user.id),
                details={"role": row.role},
                request_id=request_id,
            )
            return OperatorGrantRead(
                user_id=user.id,
                email=user.email,
                full_name=user.full_name,
                role=OperatorRole(row.role),
                added_at=row.added_at,
                revoked_at=row.revoked_at,
                note=row.note,
            )

    async def list_operators(self, *, include_revoked: bool = False) -> list[OperatorGrantRead]:
        async with system_session(self._sessions) as s:
            rows = await PlatformOpsRepository(s).list_operators(include_revoked=include_revoked)
            return [
                OperatorGrantRead(
                    user_id=u.id,
                    email=u.email,
                    full_name=u.full_name,
                    role=OperatorRole(o.role),
                    added_at=o.added_at,
                    revoked_at=o.revoked_at,
                    note=o.note,
                )
                for o, u in rows
            ]

    async def audit_for_user(self, user_id: uuid.UUID) -> list[OpsAuditRead]:
        async with system_session(self._sessions) as s:
            rows = await PlatformOpsRepository(s).audit_for(OpsAuditTarget.USER, str(user_id))
            return [
                OpsAuditRead(
                    id=r.id,
                    at=r.at,
                    actor_user_id=r.actor_user_id,
                    actor_label=r.actor_label,
                    action=r.action,
                    target_type=r.target_type,
                    target_id=r.target_id,
                    details=dict(r.details),
                    request_id=r.request_id,
                )
                for r in rows
            ]

    @staticmethod
    async def audit(
        repo: PlatformOpsRepository,
        *,
        actor: Operator | None,
        action: str,
        target_type: str,
        target_id: str,
        details: Mapping[str, Any] | None = None,
        request_id: str | None = None,
    ) -> None:
        """One `ops_audit` row, in the caller's transaction (`repo`'s session). `actor` None is
        the command line."""
        await repo.add_audit(
            actor_user_id=actor.user_id if actor else None,
            actor_label=actor.email if actor else CLI_ACTOR_LABEL,
            action=action,
            target_type=target_type,
            target_id=target_id,
            details=details or {},
            request_id=request_id
            if request_id is not None
            else (actor.request_id if actor else None),
            at=clock.now(),
        )

    # ---------------------------------------------------------------- the platform workspace

    @staticmethod
    def platform_context(request_id: str | None = None) -> TenantContext:
        """The tenant context platform-level AI runs (regulatory watch) run under: the platform
        system workspace, as the system."""
        return TenantContext(
            tenant_id=PLATFORM_TENANT_ID, actor_type=ActorType.SYSTEM, request_id=request_id
        )

"""Resolve a verified token (Principal) to our tenant, user and role.

Two short transactions: one without a tenant (global identity tables: which user, which tenant),
then one inside that tenant (the membership, protected by RLS).
"""

from __future__ import annotations

import uuid

import structlog

from app.clients.auth.base import Principal
from app.core import copy
from app.core.access_policy import AccessPolicy, member_policy
from app.core.constants import ActorType, MembershipStatus, Role, TenantStatus
from app.core.exceptions import PermissionDeniedError, UnauthorizedError
from app.core.tenancy import TenantContext
from app.db.entities import EntityForbiddenError
from app.db.session import SessionMaker, system_session, tenant_session
from app.models.membership import Membership
from app.repositories.entity import LegalEntityRepository, MembershipEntityRepository
from app.repositories.identity import AuthIdentityRepository, TenantRepository, UserRepository
from app.repositories.membership import MembershipRepository
from app.repositories.platform_access import CustomRoleRepository
from app.repositories.screening import SignupScreeningRepository
from app.schemas.auth import CurrentUser


async def membership_access(
    roles: CustomRoleRepository, membership: Membership
) -> tuple[AccessPolicy, str | None]:
    """A member's access and their custom role's name (ADR 0145). Call inside the tenant's
    transaction: the custom role is read under RLS."""
    role = Role(membership.role)
    if membership.custom_role_id is None or role is Role.OWNER:
        return member_policy(role, None), None
    custom = await roles.get(membership.custom_role_id)
    if custom is None or custom.archived_at is not None:
        return member_policy(role, None, custom_assigned=True), None
    return member_policy(role, (custom.permissions, custom.hidden_fields)), custom.name


class AuthService:
    def __init__(self, sessions: SessionMaker) -> None:
        self._sessions = sessions

    async def resolve(
        self, principal: Principal, *, entity_id: uuid.UUID | None = None
    ) -> CurrentUser:
        """`entity_id`: the legal entity the caller chose (`X-Entity-Id`, ADR 0130 §3); it must be
        live and, for a member limited to entities, one of theirs (else 403)."""
        if not principal.org_external_id:
            raise PermissionDeniedError("Choose a workspace to continue.")

        async with system_session(self._sessions) as s:
            identity = await AuthIdentityRepository(s).find(principal.provider, principal.subject)
            if identity is None:
                raise UnauthorizedError(
                    "This account isn't set up yet.", context={"subject": principal.subject}
                )
            user = await UserRepository(s).get(identity.user_id)
            tenant = await TenantRepository(s).get_by_external_org_id(principal.org_external_id)
            if user is None or not user.is_active:
                raise UnauthorizedError("This account is disabled.")
            if tenant is None:
                if await SignupScreeningRepository(s).refused_org(principal.org_external_id):
                    raise PermissionDeniedError(
                        copy.SETUP["workspace_refused"],
                        context={"org": principal.org_external_id},
                        details={"code": "workspace_refused"},
                    )
                raise PermissionDeniedError(
                    "This workspace isn't set up yet.",
                    context={"org": principal.org_external_id},
                )
            if tenant.status == TenantStatus.DELETED:
                raise PermissionDeniedError(copy.DATA_RIGHTS["workspace_deleted"])
            if tenant.status != TenantStatus.ACTIVE:
                raise PermissionDeniedError("This workspace is suspended.")
            user_id, email, tenant_id = user.id, user.email, tenant.id
            require_two_factor = tenant.require_two_factor

        ctx = TenantContext(tenant_id=tenant_id, actor_type=ActorType.SYSTEM)
        async with tenant_session(ctx, self._sessions) as s:
            membership = await MembershipRepository(s).get_by_user(user_id)
            if membership is None or membership.status != MembershipStatus.ACTIVE:
                raise PermissionDeniedError("You don't have access to this workspace.")
            role = Role(membership.role)
            membership_id = membership.id
            limited, live_entities = await MembershipEntityRepository(s).scope_of(membership.id)
            scope = frozenset(limited) if limited and role is not Role.OWNER else None
            chosen = entity_id
            if chosen is not None:
                live = await LegalEntityRepository(s).get_live(chosen)
                if live is None or (scope is not None and chosen not in scope):
                    raise EntityForbiddenError(chosen)
            elif scope is not None and live_entities:
                # A restricted member's new records default to their home entity.
                chosen = live_entities[0]
            policy, custom_name = await membership_access(CustomRoleRepository(s), membership)
            custom_role_id = membership.custom_role_id if custom_name is not None else None

        # ADR 0119 §3: checked on every request, after membership (non-members learn nothing).
        if require_two_factor and not principal.second_factor_verified:
            raise PermissionDeniedError(
                copy.SETUP["two_factor_required"],
                context={"tenant_id": str(tenant_id)},
                details={"code": "two_factor_required"},
            )

        structlog.contextvars.bind_contextvars(user_id=str(user_id), tenant_id=str(tenant_id))
        return CurrentUser(
            user_id=user_id,
            tenant_id=tenant_id,
            membership_id=membership_id,
            role=role,
            email=email,
            permissions=policy.permissions,
            two_factor=principal.second_factor_verified,
            entity_ids=scope,
            entity_id=chosen,
            custom_role_id=custom_role_id,
            custom_role_name=custom_name,
            hidden_fields=policy.hidden,
        )

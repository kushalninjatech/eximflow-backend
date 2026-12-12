"""Resolve a verified token (Principal) to our tenant, user and role.

Two short transactions: one without a tenant (global identity tables: which user, which tenant),
then one inside that tenant (the membership, protected by RLS).

Just-in-time provisioning (ADR 0262): for a verified Clerk token whose user or membership the
webhooks (ADR 0037, 0077) haven't delivered yet, the missing rows are created from what Clerk's
Backend API says (never from token claims), through the same helpers the webhooks use. The tenant
itself is never created here. A "no" or an unreachable Clerk keeps today's 401/403 and is
remembered for a minute per process, so a bad client can't make us call Clerk on every request.
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from datetime import datetime, timedelta

import structlog

from app.clients.auth.base import DirectoryError, OrganizationDirectory, Principal
from app.clients.auth.factory import build_organization_directory, get_organization_directory
from app.core import clock, copy
from app.core.access_policy import AccessPolicy, member_policy
from app.core.config import Settings, get_settings
from app.core.constants import ActorType, MembershipStatus, Role, TenantStatus
from app.core.exceptions import PermissionDeniedError, UnauthorizedError
from app.core.localization import use_member_language
from app.core.logging import get_logger
from app.core.platform_ops_constants import STAFF_ORG_NOT_A_WORKSPACE_CODE, PlatformHold
from app.core.tenancy import TenantContext
from app.db.entities import EntityForbiddenError
from app.db.session import DbSession, SessionMaker, system_session, tenant_session
from app.models.membership import Membership
from app.repositories.entity import LegalEntityRepository, MembershipEntityRepository
from app.repositories.identity import AuthIdentityRepository, TenantRepository, UserRepository
from app.repositories.membership import MembershipRepository
from app.repositories.platform_access import CustomRoleRepository
from app.repositories.screening import SignupScreeningRepository
from app.schemas.auth import CurrentUser
from app.services.clerk_sync_service import ensure_membership, ensure_user, full_name
from app.services.platform_ops_service import staff_org_id
from app.services.workspace_hold_service import current_hold

log = get_logger("auth")

# The only provider whose directory backs just-in-time provisioning (ADR 0262): `Principal.provider`
# of a verified Clerk token (the OIDC verifier reports `AUTH_PROVIDER`).
JIT_PROVIDER = "clerk"
NEGATIVE_TTL = timedelta(seconds=60)
NEGATIVE_MAX_ENTRIES = 10_000

NOT_SET_UP = "This account isn't set up yet."
NO_ACCESS = "You don't have access to this workspace."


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


async def member_entities(
    s: DbSession, membership: Membership, chosen: uuid.UUID | None = None
) -> tuple[frozenset[uuid.UUID] | None, uuid.UUID | None]:
    """A member's legal entities (None: every entity) and the entity they work in: `chosen`
    (`X-Entity-Id`, must be live and theirs, else EntityForbiddenError) or, for a restricted
    member, their home entity (ADR 0130 §3). Call inside the tenant's transaction."""
    role = Role(membership.role)
    limited, live_entities = await MembershipEntityRepository(s).scope_of(membership.id)
    scope = frozenset(limited) if limited and role is not Role.OWNER else None
    if chosen is not None:
        live = await LegalEntityRepository(s).get_live(chosen)
        if live is None or (scope is not None and chosen not in scope):
            raise EntityForbiddenError(chosen)
    elif scope is not None and live_entities:
        # A restricted member's new records default to their home entity.
        chosen = live_entities[0]
    return scope, chosen


class NegativeCache:
    """Process-local "the provider said no (or didn't answer)" memory, keyed by the lookup and
    (`provider`, `subject`, `org`), for `ttl`. Bounded: expired entries go first, then the
    oldest."""

    def __init__(self, ttl: timedelta = NEGATIVE_TTL, max_entries: int = NEGATIVE_MAX_ENTRIES):
        self._ttl = ttl
        self._max = max_entries
        self._until: dict[tuple[str, str, str, str], datetime] = {}

    def __len__(self) -> int:
        return len(self._until)

    def hit(self, key: tuple[str, str, str, str]) -> bool:
        until = self._until.get(key)
        if until is None:
            return False
        if until <= clock.now():
            del self._until[key]
            return False
        return True

    def add(self, key: tuple[str, str, str, str]) -> None:
        now = clock.now()
        if key not in self._until and len(self._until) >= self._max:
            for stale in [k for k, until in self._until.items() if until <= now]:
                del self._until[stale]
            while len(self._until) >= self._max:
                del self._until[next(iter(self._until))]
        self._until.pop(key, None)
        self._until[key] = now + self._ttl

    def clear(self) -> None:
        self._until.clear()


# One per process (ADR 0262): every request builds its own AuthService.
negative_cache = NegativeCache()


def jit_directory(settings: Settings | None = None) -> OrganizationDirectory | None:
    """The directory just-in-time provisioning may ask: only with `AUTH_PROVIDER=clerk` and a
    Clerk secret key configured (ADR 0262); None otherwise (`fake`, `oidc`)."""
    current = settings or get_settings()
    if current.auth_provider != JIT_PROVIDER or current.clerk_secret_key is None:
        return None
    if settings is None:
        return get_organization_directory()  # the process's one
    return build_organization_directory(current)


@dataclass(frozen=True)
class _Account:
    user_id: uuid.UUID
    email: str
    tenant_id: uuid.UUID
    require_two_factor: bool
    locale: str | None = None  # --- #338 languages: the member's profile language
    # --- #714 platform holds (ADR 0704): the member stays signed in; `get_current_user` refuses
    # every route but the two that explain the hold.
    hold: PlatformHold | None = None


@dataclass(frozen=True)
class _Access:
    membership_id: uuid.UUID
    custom_role_id: uuid.UUID | None  # set only while the custom role is live
    role: Role
    scope: frozenset[uuid.UUID] | None
    entity_id: uuid.UUID | None
    policy: AccessPolicy
    custom_name: str | None


class AuthService:
    def __init__(
        self, sessions: SessionMaker, directory: OrganizationDirectory | None = None
    ) -> None:
        """`directory`: the auth provider's directory for just-in-time provisioning (ADR 0262);
        by default the configured one (`jit_directory`), looked up only when a row is missing."""
        self._sessions = sessions
        self._directory = directory
        self._directory_resolved = directory is not None

    async def resolve(
        self, principal: Principal, *, entity_id: uuid.UUID | None = None
    ) -> CurrentUser:
        """`entity_id`: the legal entity the caller chose (`X-Entity-Id`, ADR 0130 §3); it must be
        live and, for a member limited to entities, one of theirs (else 403)."""
        if not principal.org_external_id:
            raise PermissionDeniedError("Choose a workspace to continue.")
        org = principal.org_external_id
        # --- #168 platform operators: a staff-organisation token is never a workspace member,
        # even if a tenant somehow carries the staff organisation's id (ADR 0269).
        if org == staff_org_id(get_settings()):
            log.warning("staff_org_token_on_tenant_api", org=org)
            raise PermissionDeniedError(
                copy.OPS["staff_org_not_a_workspace"],
                details={"code": STAFF_ORG_NOT_A_WORKSPACE_CODE},
            )
        # --- end #168

        async with system_session(self._sessions) as s:
            identity = await AuthIdentityRepository(s).find(principal.provider, principal.subject)
            account = (
                await self._account(s, principal, identity.user_id)
                if identity is not None
                else None
            )
        if account is None:
            # No auth identity yet (ADR 0262): ask the provider, else 401 as before.
            user_id = await self._provision_user(principal, org)
            if user_id is None:
                raise UnauthorizedError(NOT_SET_UP, context={"subject": principal.subject})
            async with system_session(self._sessions) as s:
                account = await self._account(s, principal, user_id)

        ctx = TenantContext(tenant_id=account.tenant_id, actor_type=ActorType.SYSTEM)
        async with tenant_session(ctx, self._sessions) as s:
            membership = await MembershipRepository(s).get_by_user(account.user_id)
            access = (
                await self._access(s, membership, entity_id) if membership is not None else None
            )
        if access is None:
            # No membership yet (ADR 0262): ask the provider, else 403 as before.
            if not await self._provision_membership(principal, org, account):
                raise PermissionDeniedError(NO_ACCESS)
            async with tenant_session(ctx, self._sessions) as s:
                membership = await MembershipRepository(s).get_by_user(account.user_id)
                if membership is None:
                    raise PermissionDeniedError(NO_ACCESS)
                access = await self._access(s, membership, entity_id)

        tenant_id, user_id = account.tenant_id, account.user_id
        # ADR 0119 §3: checked on every request, after membership (non-members learn nothing).
        if account.require_two_factor and not principal.second_factor_verified:
            raise PermissionDeniedError(
                copy.SETUP["two_factor_required"],
                context={"tenant_id": str(tenant_id)},
                details={"code": "two_factor_required"},
            )

        structlog.contextvars.bind_contextvars(user_id=str(user_id), tenant_id=str(tenant_id))
        use_member_language(account.locale)  # --- #338 languages (ADR 0419)
        return CurrentUser(
            user_id=user_id,
            tenant_id=tenant_id,
            membership_id=access.membership_id,
            role=access.role,
            email=account.email,
            permissions=access.policy.permissions,
            two_factor=principal.second_factor_verified,
            entity_ids=access.scope,
            entity_id=access.entity_id,
            custom_role_id=access.custom_role_id,
            custom_role_name=access.custom_name,
            hidden_fields=access.policy.hidden,
            workspace_hold=account.hold,  # --- #714 platform holds
        )

    async def _account(self, s: DbSession, principal: Principal, user_id: uuid.UUID) -> _Account:
        """The user and the token's tenant, inside the global transaction; 401/403 as before."""
        org = principal.org_external_id or ""
        user = await UserRepository(s).get(user_id)
        tenant = await TenantRepository(s).get_by_external_org_id(org)
        if user is None or not user.is_active:
            raise UnauthorizedError("This account is disabled.")
        if tenant is None:
            if await SignupScreeningRepository(s).refused_org(org):
                raise _refused(org)
            raise PermissionDeniedError(
                "This workspace isn't set up yet.",
                context={"org": org},
            )
        if tenant.status == TenantStatus.DELETED:
            raise PermissionDeniedError(copy.DATA_RIGHTS["workspace_deleted"])
        if tenant.status != TenantStatus.ACTIVE:
            raise PermissionDeniedError("This workspace is suspended.")
        return _Account(
            user.id,
            user.email,
            tenant.id,
            tenant.require_two_factor,
            user.locale,
            current_hold(tenant),  # --- #714 platform holds
        )

    async def _access(
        self, s: DbSession, membership: Membership, entity_id: uuid.UUID | None
    ) -> _Access:
        """The member's role, entity scope and policy, inside the tenant's transaction."""
        if membership.status != MembershipStatus.ACTIVE:
            raise PermissionDeniedError(NO_ACCESS)
        role = Role(membership.role)
        scope, chosen = await member_entities(s, membership, entity_id)
        policy, custom_name = await membership_access(CustomRoleRepository(s), membership)
        custom_role_id = membership.custom_role_id if custom_name is not None else None
        return _Access(membership.id, custom_role_id, role, scope, chosen, policy, custom_name)

    # ---------------------------------------------------------------- just in time (ADR 0262)

    def _jit_directory(self, principal: Principal) -> OrganizationDirectory | None:
        if principal.provider != JIT_PROVIDER:
            return None  # `fake` and `oidc` behave exactly as before
        if not self._directory_resolved:
            self._directory = jit_directory()
            self._directory_resolved = True
        return self._directory

    async def _provision_user(self, principal: Principal, org: str) -> uuid.UUID | None:
        """Create the user and auth identity from the provider's directory; None when the
        provider has no such user or can't be asked (the caller answers 401)."""
        directory = self._jit_directory(principal)
        if directory is None:
            return None
        # A refused (screened-out) organization answers as it always has, without asking.
        async with system_session(self._sessions) as s:
            known = await TenantRepository(s).get_by_external_org_id(org)
            if known is None and await SignupScreeningRepository(s).refused_org(org):
                raise _refused(org)
        key = ("user", principal.provider, principal.subject, org)
        if negative_cache.hit(key):
            return None
        try:
            found = await directory.get_user(principal.subject)
        except DirectoryError as exc:
            log.warning("jit_lookup_failed", lookup="user", org=org, error=str(exc))
            negative_cache.add(key)
            return None
        if found is None or found.subject != principal.subject or "@" not in found.email:
            negative_cache.add(key)
            return None
        email = found.email.strip().lower()
        try:
            user_id = await ensure_user(
                self._sessions,
                provider=principal.provider,
                subject=principal.subject,
                email=email,
                name=full_name(found.first_name, found.last_name, email.split("@")[0]),
                update=False,
            )
        except Exception:
            # Lost a race (ADR 0262 §4): a parallel first request or the `user.*` webhook linked
            # the identity first and a unique key refused our insert. Theirs is the answer. Services
            # can't import SQLAlchemy's IntegrityError, so the re-read decides; else re-raised.
            linked = await self._linked_user(principal)
            if linked is None:
                raise
            log.info("jit_user_converged", user_id=str(linked))
            return linked
        log.info("jit_user_provisioned", user_id=str(user_id))
        return user_id

    async def _provision_membership(
        self, principal: Principal, org: str, account: _Account
    ) -> bool:
        """Create the membership of the token's own tenant from the provider's directory, with
        the role the membership webhook would give it (ADR 0077), audited. False when the
        provider has no such membership or can't be asked (the caller answers 403)."""
        directory = self._jit_directory(principal)
        if directory is None:
            return False
        key = ("membership", principal.provider, principal.subject, org)
        if negative_cache.hit(key):
            return False
        try:
            found = await directory.get_membership(org, principal.subject)
        except DirectoryError as exc:
            log.warning("jit_lookup_failed", lookup="membership", org=org, error=str(exc))
            negative_cache.add(key)
            return False
        # Only the membership of the exact organization the token names (= `account.tenant_id`).
        if found is None or (found.org_external_id, found.user_subject) != (
            org,
            principal.subject,
        ):
            negative_cache.add(key)
            return False
        try:
            await ensure_membership(
                self._sessions,
                account.tenant_id,
                account.user_id,
                email=account.email,
                is_creator=found.org_created_by == principal.subject,
                # Never re-enables a member removed here (ADR 0077): only a missing one is created.
                reactivate=False,
            )
        except Exception:
            # Lost a race (ADR 0262 §4): a parallel first request or the membership webhook
            # created it first and the unique key refused ours. The caller reads theirs.
            if not await self._has_membership(account):
                raise
            log.info("jit_membership_converged", tenant_id=str(account.tenant_id))
            return True
        log.info("jit_membership_provisioned", tenant_id=str(account.tenant_id))
        return True

    async def _linked_user(self, principal: Principal) -> uuid.UUID | None:
        async with system_session(self._sessions) as s:
            identity = await AuthIdentityRepository(s).find(principal.provider, principal.subject)
        return identity.user_id if identity is not None else None

    async def _has_membership(self, account: _Account) -> bool:
        ctx = TenantContext(tenant_id=account.tenant_id, actor_type=ActorType.SYSTEM)
        async with tenant_session(ctx, self._sessions) as s:
            return await MembershipRepository(s).get_by_user(account.user_id) is not None


def _refused(org: str) -> PermissionDeniedError:
    return PermissionDeniedError(
        copy.SETUP["workspace_refused"],
        context={"org": org},
        details={"code": "workspace_refused"},
    )

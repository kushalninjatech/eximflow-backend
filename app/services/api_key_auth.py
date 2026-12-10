"""Authenticating a request made with a workspace API key (ADR 0146).

Runs before any tenant is known, in short transactions of its own (like the Tally bridge keys,
ADR 0115): the key's public id finds its workspace through a SECURITY DEFINER lookup that returns a
tenant id only; the token's hash is then compared inside that workspace's own transaction (RLS on).
Unknown, revoked and expired keys, keys of another workspace and keys whose member left all look
the same from outside: 401.

A recognised key then passes, in order: the operation must be in the public API (403), the key
must hold its scope (403), the client address must be in the key's allow-list (403), and the
key's rate limit (429). Every one of these outcomes is written to the key's request log (the
audit of key use), in that same transaction; refused requests are logged before they are refused.

The key acts for its member: the request's principal is that member with permissions narrowed to
the key's scopes and the member's own field policy (hidden fields never shrink through a key),
and the member's legal entities, read at each request (ADR 0130 §3; `X-Entity-Id` is honoured as
for a session, refused only after the key's own checks, logged as `entity_forbidden`).
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass

from app.clients.ratelimit.base import RateLimiter, RateLimiterUnavailableError
from app.core import api_keys, clock, copy
from app.core.access_policy import AccessPolicy
from app.core.constants import ActorType, MembershipStatus, Role, TenantStatus
from app.core.exceptions import (
    AppError,
    PermissionDeniedError,
    TooManyRequestsError,
    UnauthorizedError,
)
from app.core.ids import new_id
from app.core.logging import get_logger
from app.core.platform_constants import (
    LAST_USED_RESOLUTION_S,
    ApiKeyOutcome,
    ApiKeyStatus,
    ApiScope,
    scope_permissions,
)
from app.core.public_api import required_scope
from app.core.tenancy import TenantContext
from app.db.entities import EntityForbiddenError
from app.db.session import SessionMaker, system_session, tenant_session
from app.models.platform_access import ApiKey, ApiKeyRequest
from app.repositories.identity import TenantRepository
from app.repositories.platform_access import (
    ApiKeyRepository,
    ApiKeyRequestRepository,
    CustomRoleRepository,
)
from app.schemas.auth import CurrentUser
from app.services.auth_service import member_entities, membership_access
from app.services.workspace_hold_service import current_hold, hold_refusal

log = get_logger("api_keys")


@dataclass(frozen=True)
class KeyRequest:
    """What the authenticator needs to know about the HTTP request."""

    method: str
    path: str
    operation: str | None
    ip: str | None
    request_id: str | None


@dataclass(frozen=True)
class RateSettings:
    enabled: bool
    default_per_minute: int


def key_scopes(key: ApiKey) -> frozenset[ApiScope]:
    known = {s.value: s for s in ApiScope}
    return frozenset(known[v] for v in key.scopes if v in known)


def key_policy(member: AccessPolicy, scopes: frozenset[ApiScope]) -> AccessPolicy:
    """At most what the member may do, within the key's scopes; fields as the member sees them."""
    return member.narrow(permissions=scope_permissions(scopes))


class ApiKeyAuthenticator:
    def __init__(self, sessions: SessionMaker, limiter: RateLimiter, rates: RateSettings) -> None:
        self._sessions = sessions
        self._limiter = limiter
        self._rates = rates

    async def authenticate(
        self, token: str, request: KeyRequest, *, entity_id: uuid.UUID | None = None
    ) -> CurrentUser:
        parsed = api_keys.parse(token)
        if parsed is None:
            raise UnauthorizedError(copy.PLATFORM_ACCESS["key_unauthorized"])
        async with system_session(self._sessions) as s:
            tenant_id = await ApiKeyRepository(s).tenant_for_key(parsed.key_id)
            tenant = await TenantRepository(s).get(tenant_id) if tenant_id is not None else None
            if tenant is None or tenant.status != TenantStatus.ACTIVE.value:
                raise UnauthorizedError(copy.PLATFORM_ACCESS["key_unauthorized"])
        ctx = TenantContext(tenant_id=tenant.id, actor_type=ActorType.SYSTEM)
        now = clock.now()
        refusal: AppError | None = None
        entity_refusal: EntityForbiddenError | None = None
        async with tenant_session(ctx, self._sessions) as s:
            keys = ApiKeyRepository(s)
            key = await keys.by_key_id(parsed.key_id)
            usable = (
                key is not None
                and key.status == ApiKeyStatus.ACTIVE.value
                and (key.expires_at is None or key.expires_at > now)
                and api_keys.matches(parsed.token, key.secret_hash)
            )
            if not usable or key is None:
                raise UnauthorizedError(copy.PLATFORM_ACCESS["key_unauthorized"])
            # --- #714 platform holds (ADR 0704): a genuine key of a held workspace is refused
            # with the hold's code (an unknown or wrong key learns nothing about the hold).
            if (held := current_hold(tenant)) is not None:
                raise hold_refusal(held)
            holder = await keys.holder(key.member_id)
            if (
                holder is None
                or holder.membership.status != MembershipStatus.ACTIVE.value
                or not holder.user.is_active
            ):
                raise UnauthorizedError(copy.PLATFORM_ACCESS["key_unauthorized"])
            member_policy, custom_name = await membership_access(
                CustomRoleRepository(s), holder.membership
            )
            try:
                entity_scope, working_entity = await member_entities(
                    s, holder.membership, entity_id
                )
            except EntityForbiddenError as exc:
                # Raised after the block: raising here would roll back the request-log row.
                entity_refusal = exc
                entity_scope, working_entity = frozenset(), None
            scopes = key_scopes(key)
            outcome, refusal = await self._check(key, scopes, request)
            if refusal is None and entity_refusal is not None:
                outcome = ApiKeyOutcome.ENTITY_FORBIDDEN
            await ApiKeyRequestRepository(s).log(
                ApiKeyRequest(
                    id=new_id(),
                    tenant_id=tenant.id,
                    api_key_id=key.id,
                    created_at=now,
                    method=request.method[:8],
                    operation=request.operation[:80] if request.operation else None,
                    path=request.path[:500],
                    ip=request.ip[:64] if request.ip else None,
                    request_id=request.request_id[:64] if request.request_id else None,
                    outcome=outcome.value,
                )
            )
            await keys.touch(key, now=now, ip=request.ip, resolution_s=LAST_USED_RESOLUTION_S)
            policy = key_policy(member_policy, scopes)
            principal = CurrentUser(
                user_id=holder.user.id,
                tenant_id=tenant.id,
                membership_id=holder.membership.id,
                role=Role(holder.membership.role),
                email=holder.user.email,
                permissions=policy.permissions,
                custom_role_id=holder.membership.custom_role_id if custom_name else None,
                custom_role_name=custom_name,
                hidden_fields=policy.hidden,
                api_key_id=key.id,
                entity_ids=entity_scope,
                entity_id=working_entity,
            )
        if refusal is not None:
            log.info(
                "api_key_refused",
                api_key_id=str(principal.api_key_id),
                outcome=outcome.value,
                operation=request.operation,
            )
            raise refusal
        if entity_refusal is not None:
            raise entity_refusal
        return principal

    async def _check(
        self, key: ApiKey, scopes: frozenset[ApiScope], request: KeyRequest
    ) -> tuple[ApiKeyOutcome, AppError | None]:
        scope = required_scope(request.operation)
        if scope is None:
            return ApiKeyOutcome.ROUTE_NOT_PUBLIC, PermissionDeniedError(
                copy.PLATFORM_ACCESS["key_route_not_public"],
                details={"code": "api_key_route_not_public"},
            )
        if scope not in scopes:
            return ApiKeyOutcome.SCOPE_MISSING, PermissionDeniedError(
                copy.PLATFORM_ACCESS["key_scope_missing"].format(scope=scope.value),
                details={"code": "api_key_scope_missing", "scope": scope.value},
            )
        if not api_keys.ip_allowed(request.ip, key.ip_allowlist):
            return ApiKeyOutcome.IP_DENIED, PermissionDeniedError(
                copy.PLATFORM_ACCESS["key_ip_denied"], details={"code": "api_key_ip_denied"}
            )
        retry_after = await self._over_limit(key)
        if retry_after is not None:
            return ApiKeyOutcome.RATE_LIMITED, TooManyRequestsError(
                copy.PLATFORM_ACCESS["key_rate_limited"].format(seconds=retry_after),
                retry_after_s=retry_after,
                details={"code": "api_key_rate_limited"},
            )
        return ApiKeyOutcome.ALLOWED, None

    async def _over_limit(self, key: ApiKey) -> int | None:
        """Seconds to wait when the key is over its per-minute limit. The counter store being
        down lets the request through (logged): keys are already authenticated, and refusing
        every integration during a Redis blip is worse than an unmetered minute."""
        if not self._rates.enabled:
            return None
        limit = key.rate_limit_per_minute or self._rates.default_per_minute
        try:
            decision = await self._limiter.hit(f"api-key:{key.key_id}", limit=limit, window_s=60)
        except RateLimiterUnavailableError:
            log.warning("api_key_rate_limiter_unavailable", api_key_id=str(key.id))
            return None
        return None if decision.allowed else max(1, decision.retry_after_s)


def is_api_key(token: str) -> bool:
    return api_keys.looks_like_api_key(token)

"""Who may call `/ops/v1` (#168, ADR 0269).

`get_operator` refuses, in this order (non-operators learn nothing about step-up):
1. no or an invalid bearer → 401; a workspace API key (`efk_…`) → 403 `operator_only`;
2. staff organisation unset/blank, or the token's organisation isn't it → 403 `operator_only`;
3. no identity, inactive user, or no active `platform_operators` row → 403 `operator_only`;
4. an operator without a recent second factor → 401 `step_up_required`.
Every refusal counts towards the per-IP auth-failure limit, like a bad token.
"""

from __future__ import annotations

from collections.abc import Awaitable, Callable
from typing import TypeVar

import structlog
from fastapi import Depends, Request
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer

from app.api.deps import get_auth, get_session_factory
from app.api.ratelimits import get_request_rate_limiter, record_auth_failure
from app.clients.auth.base import AuthProvider
from app.clients.ratelimit.base import RateLimiter
from app.core.config import get_settings
from app.core.exceptions import AppError, UnauthorizedError
from app.core.platform_ops_constants import OperatorRole
from app.db.session import SessionMaker
from app.schemas.platform_ops import Operator
from app.services.api_key_auth import is_api_key
from app.services.platform_ops_service import PlatformOpsService, refuse

_ops_bearer = HTTPBearer(
    auto_error=False,
    scheme_name="OpsSession",
    description="A Clerk session token from the EximFlow staff organisation.",
)


def get_platform_ops_service(
    sessions: SessionMaker = Depends(get_session_factory),
) -> PlatformOpsService:
    return PlatformOpsService(sessions, get_settings())


async def get_operator(
    request: Request,
    credentials: HTTPAuthorizationCredentials | None = Depends(_ops_bearer),
    sessions: SessionMaker = Depends(get_session_factory),
    auth: AuthProvider = Depends(get_auth),
    limiter: RateLimiter = Depends(get_request_rate_limiter),
) -> Operator:
    """The platform operator behind this request (see the module docstring)."""
    try:
        if credentials is None:
            raise UnauthorizedError("Sign in to continue.")
        if is_api_key(credentials.credentials):
            raise refuse("api_key", org=None)
        principal = await auth.verify(credentials.credentials)
        rid = getattr(request.state, "request_id", None)
        operator = await PlatformOpsService(sessions, get_settings()).resolve_operator(
            principal, request_id=rid if isinstance(rid, str) else None
        )
    except AppError as exc:
        if exc.http_status in (401, 403):
            await record_auth_failure(request, limiter)
        raise
    structlog.contextvars.bind_contextvars(operator_user_id=str(operator.user_id))
    return operator


# Deny by default for writes (ADR 0269): any method but these needs a role in `WRITE_ROLES`,
# unless the endpoint widens it explicitly with `ops_write_roles(...)`.
SAFE_METHODS = frozenset({"GET", "HEAD", "OPTIONS"})
WRITE_ROLES: frozenset[OperatorRole] = frozenset({OperatorRole.OPERATOR})
_WRITE_ROLES_ATTR = "__ops_write_roles__"
_F = TypeVar("_F", bound=Callable[..., object])


def ops_write_roles(*roles: OperatorRole) -> Callable[[_F], _F]:
    """Mark an `/ops/v1` write endpoint as open to `roles` (e.g. #171's approve/reject for
    reviewers). Without it, writes need `WRITE_ROLES`."""
    allowed = frozenset(roles)

    def mark(endpoint: _F) -> _F:
        setattr(endpoint, _WRITE_ROLES_ATTR, allowed)
        return endpoint

    return mark


def write_roles_for(endpoint: object) -> frozenset[OperatorRole]:
    found = getattr(endpoint, _WRITE_ROLES_ATTR, None)
    return found if isinstance(found, frozenset) else WRITE_ROLES


async def ops_write_guard(
    request: Request,
    operator: Operator = Depends(get_operator),
    limiter: RateLimiter = Depends(get_request_rate_limiter),
) -> None:
    """Router-level: reads pass; a write needs a role the endpoint allows (default `operator`)."""
    if request.method.upper() in SAFE_METHODS:
        return
    route = request.scope.get("route")
    if operator.role not in write_roles_for(getattr(route, "endpoint", None)):
        await record_auth_failure(request, limiter)
        raise refuse("write_role_not_allowed", org=None)


def require_operator(*roles: OperatorRole) -> Callable[..., Awaitable[Operator]]:
    """An operator holding one of `roles` (for later routes, e.g. #171's approve/reject)."""
    allowed = frozenset(roles)

    async def _require(
        request: Request,
        operator: Operator = Depends(get_operator),
        limiter: RateLimiter = Depends(get_request_rate_limiter),
    ) -> Operator:
        if operator.role not in allowed:
            await record_auth_failure(request, limiter)
            raise refuse("role_not_allowed", org=None)
        return operator

    return _require

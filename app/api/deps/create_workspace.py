"""#28 create workspace (ADR 0457)

Moved from `app/api/deps.py` by #799; unchanged."""

from __future__ import annotations

import structlog
from fastapi import Depends, Request
from fastapi.security import HTTPAuthorizationCredentials

from app.api.deps.base import _bearer, get_auth, get_session_factory
from app.api.ratelimits import (
    LimitScope,
    enforce,
    get_request_rate_limiter,
    record_auth_failure,
)
from app.clients.auth.base import (
    AuthProvider,
    OrganizationDirectory,
)
from app.clients.auth.factory import get_organization_directory
from app.clients.ratelimit.base import RateLimiter
from app.core import copy
from app.core.config import get_settings
from app.core.exceptions import UnauthorizedError
from app.db.session import SessionMaker
from app.schemas.workspace_create import SignedInUser
from app.services.api_key_auth import is_api_key
from app.services.workspace_creation_service import (
    WorkspaceCreationService,
    resolve_signed_in_user,
)


def get_workspace_directory() -> OrganizationDirectory | None:
    """The auth provider's directory that creates organizations; overridden in tests."""
    return get_organization_directory()


async def get_signed_in_user(
    request: Request,
    credentials: HTTPAuthorizationCredentials | None = Depends(_bearer),
    sessions: SessionMaker = Depends(get_session_factory),
    auth: AuthProvider = Depends(get_auth),
    limiter: RateLimiter = Depends(get_request_rate_limiter),
    directory: OrganizationDirectory | None = Depends(get_workspace_directory),
) -> SignedInUser:
    """A verified person, with or without an active organization or membership (only
    `POST /workspaces` uses it). Workspace API keys are refused. Refused tokens count towards
    the per-IP limit, like `get_current_user`."""
    if credentials is None:
        raise UnauthorizedError("Sign in to continue.")
    try:
        if is_api_key(credentials.credentials):
            raise UnauthorizedError(copy.WORKSPACE_CREATION["api_key_refused"])
        principal = await auth.verify(credentials.credentials)
        user = await resolve_signed_in_user(sessions, principal, directory)
    except UnauthorizedError:
        await record_auth_failure(request, limiter)
        raise
    structlog.contextvars.bind_contextvars(user_id=str(user.user_id))
    return user


async def workspace_creation_limit(
    user: SignedInUser = Depends(get_signed_in_user),
    limiter: RateLimiter = Depends(get_request_rate_limiter),
) -> SignedInUser:
    """The sensitive-action limit, per person per hour (there is no tenant yet). Fails closed."""
    await enforce(
        limiter,
        f"{LimitScope.SENSITIVE}:workspaces:{user.user_id}",
        limit=get_settings().sensitive_actions_per_hour,
        window_s=3600,
        fail_open=False,
    )
    return user


def get_workspace_creation_service(
    sessions: SessionMaker = Depends(get_session_factory),
    directory: OrganizationDirectory | None = Depends(get_workspace_directory),
) -> WorkspaceCreationService:
    return WorkspaceCreationService(sessions, directory, get_settings())

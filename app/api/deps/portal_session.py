"""#182 portal session (ADR 0410 §5)

Moved from `app/api/deps.py` by #799; unchanged."""

from __future__ import annotations

import uuid

from fastapi import Depends, Request
from fastapi.security import HTTPAuthorizationCredentials

from app.api.deps.base import _bearer, get_auth, get_session_factory
from app.api.ratelimits import get_request_rate_limiter, record_auth_failure
from app.clients.auth.base import AuthProvider, OrganizationDirectory
from app.clients.auth.factory import get_organization_directory
from app.clients.ratelimit.base import RateLimiter
from app.core import copy
from app.core.exceptions import PermissionDeniedError, UnauthorizedError
from app.core.portal import WORKSPACE_HEADER, PortalErrorCode, PortalSession
from app.db.session import SessionMaker
from app.services.api_key_auth import is_api_key
from app.services.portal_session_service import (
    PortalSessionService,
    not_invited,
)


def get_portal_directory() -> OrganizationDirectory | None:
    """Where the portal resolver reads a Clerk user's verified email. Overridden in tests."""
    return get_organization_directory()


def get_portal_session_service(
    sessions: SessionMaker = Depends(get_session_factory),
    directory: OrganizationDirectory | None = Depends(get_portal_directory),
) -> PortalSessionService:
    return PortalSessionService(sessions, directory)


def _portal_workspace(request: Request) -> uuid.UUID | None:
    raw = request.headers.get(WORKSPACE_HEADER)
    if raw is None or not raw.strip():
        return None
    try:
        return uuid.UUID(raw.strip())
    except ValueError as exc:
        # Not a workspace id: no portal there.
        raise not_invited() from exc


async def get_portal_session(
    request: Request,
    credentials: HTTPAuthorizationCredentials | None = Depends(_bearer),
    sessions: SessionMaker = Depends(get_session_factory),
    auth: AuthProvider = Depends(get_auth),
    limiter: RateLimiter = Depends(get_request_rate_limiter),
    directory: OrganizationDirectory | None = Depends(get_portal_directory),
) -> PortalSession:
    """An outside person's portal session (ADR 0410 §5), never a member's. Refused tokens count
    towards the per-IP limit exactly like member tokens (ADR 0066); API keys never open it."""
    if credentials is None:
        raise UnauthorizedError(
            copy.PORTAL["sign_in_required"],
            details={"code": PortalErrorCode.SIGN_IN_REQUIRED.value},
        )
    if is_api_key(credentials.credentials):
        await record_auth_failure(request, limiter)
        raise not_invited()
    try:
        principal = await auth.verify(credentials.credentials)
    except UnauthorizedError as exc:
        await record_auth_failure(request, limiter)
        raise UnauthorizedError(
            copy.PORTAL["sign_in_required"],
            details={"code": PortalErrorCode.SIGN_IN_REQUIRED.value},
        ) from exc
    try:
        session = await PortalSessionService(sessions, directory).resolve(
            principal, _portal_workspace(request)
        )
    except PermissionDeniedError as exc:
        # A token no portal row accepts counts like a refused member token (ADR 0066).
        if (exc.details or {}).get("code") == PortalErrorCode.NOT_INVITED.value:
            await record_auth_failure(request, limiter)
        raise
    request.state.portal_session = session
    return session

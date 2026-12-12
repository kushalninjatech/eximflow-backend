"""The public share page (POR-01, #222): `/api/v1/public/shares/{token}`, with no login — thin.

No auth dependency: the token in the path is the only credential (`PublicShareService`). Every
request from one client IP counts towards 60 a minute (429 past that), before the token is looked
at. Every response, errors included, carries `Cache-Control: no-store`, `Referrer-Policy:
no-referrer` and `X-Robots-Tag: noindex`, and the request's log lines carry the token's public key
id only, never its secret.
"""

from __future__ import annotations

from collections.abc import Callable, Coroutine
from typing import Annotated, Any, Final

import structlog
from fastapi import APIRouter, Depends, Request, Response
from fastapi.routing import APIRoute

from app.api.deps.public_shares import get_public_share_service
from app.api.ratelimits import public_share_limit
from app.api.screens import screens
from app.core.exceptions import AppError, app_error_handler
from app.schemas.document import SignedUrlRead
from app.schemas.public_shares import PublicShareRead
from app.services.public_share_service import PublicShareService, redacted_token

PRIVATE_HEADERS: Final[dict[str, str]] = {
    "Cache-Control": "no-store",
    "Referrer-Policy": "no-referrer",
    "X-Robots-Tag": "noindex",
}


class PublicShareRoute(APIRoute):
    """Adds the private headers to every response of these routes, problems included."""

    def get_route_handler(self) -> Callable[[Request], Coroutine[Any, Any, Response]]:
        handler = super().get_route_handler()

        async def private(request: Request) -> Response:
            try:
                response = await handler(request)
            except AppError as exc:
                response = await app_error_handler(request, exc)
            response.headers.update(PRIVATE_HEADERS)
            return response

        return private


async def redact_token_in_logs(token: str) -> None:
    """The request's log lines carry the path; replace the token in it with its public id."""
    path = structlog.contextvars.get_contextvars().get("http_path")
    if isinstance(path, str):
        structlog.contextvars.bind_contextvars(http_path=path.replace(token, redacted_token(token)))


router = APIRouter(prefix="/public/shares", tags=["public"], route_class=PublicShareRoute)

# Redaction first, so even the rate limiter's log line never carries the token.
GUARDS = [Depends(redact_token_in_logs), Depends(public_share_limit)]
SCREENS = screens("POR-01")
PublicShareSvc = Annotated[PublicShareService, Depends(get_public_share_service)]


@router.get(
    "/{token}",
    response_model=PublicShareRead,
    dependencies=GUARDS,
    summary="A shared shipment, for someone with the link",
    openapi_extra=SCREENS,
)
async def get_public_share(token: str, service: PublicShareSvc) -> PublicShareRead:
    """No sign-in. The shipment's status (route, dates, vessel, containers, milestones) and the
    documents the link shows; the invoice value only when the link shows commercial values. Each
    view is counted. 404 `share_not_found` for a malformed or unknown token, a wrong secret or a
    link waiting for approval; 410 `share_expired` / `share_revoked` (only for the right secret);
    429 past 60 requests a minute from one address."""
    return await service.view(token)


@router.get(
    "/{token}/documents/{document_id}/download",
    response_model=SignedUrlRead,
    dependencies=GUARDS,
    summary="Download a shared document (a link valid for at most 5 minutes)",
    openapi_extra=SCREENS,
)
async def download_public_share_document(
    token: str, document_id: str, service: PublicShareSvc
) -> SignedUrlRead:
    """No sign-in. A signed URL valid for at most 5 minutes, only when the link allows downloads
    (else 403 `download_not_allowed`) and shows this document (else 404 `document_not_shared`).
    Each download is recorded on the shipment's history. The token errors are those of the page:
    404 `share_not_found`, 410 `share_expired` / `share_revoked`, 429."""
    return await service.download(token, document_id)


# Where app/api/v1/router.py includes this module's routers (#799).
ROUTER_ORDER: Final[int] = 10_000

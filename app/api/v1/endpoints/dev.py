"""Development and test support (ADR 0120 §5). Answers 404 unless the deployment allows fake
adapters (APP_ENV development or test) and uses the fake auth provider: never in staging or
production."""

from __future__ import annotations

from typing import Final

from fastapi import APIRouter, Depends, status

from app.api.deps import get_dev_workspace_service
from app.schemas.dev import DevWorkspaceCreate, DevWorkspaceRead
from app.services.dev_workspace_service import DevWorkspaceService

router = APIRouter(prefix="/dev", tags=["dev"])


@router.post(
    "/workspaces",
    response_model=DevWorkspaceRead,
    status_code=status.HTTP_201_CREATED,
    summary="Create a seeded development workspace",
)
async def create_dev_workspace(
    body: DevWorkspaceCreate,
    service: DevWorkspaceService = Depends(get_dev_workspace_service),
) -> DevWorkspaceRead:
    """A fresh workspace with a member for every role and fake bearer tokens (plain and with a
    verified second factor), optionally seeded with synthetic master data, so parallel
    end-to-end suites never share data. Development and test only (404 elsewhere)."""
    return await service.create(body)


# Where app/api/v1/router.py includes this module's routers (#799).
ROUTER_ORDER: Final[int] = 970

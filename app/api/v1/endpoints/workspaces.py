"""`POST /workspaces`: create a workspace for the signed-in person (ACC-02, ACC-05; ADR 0457)."""

from __future__ import annotations

from enum import Enum
from typing import Annotated, Final

from fastapi import APIRouter, Depends, Header, status

from app.api.deps import get_workspace_creation_service, workspace_creation_limit
from app.api.screens import screens
from app.schemas.workspace_create import SignedInUser, WorkspaceCreate, WorkspaceCreated
from app.services.workspace_creation_service import WorkspaceCreationService

router = APIRouter()
WS: list[str | Enum] = ["workspace"]


@router.post(
    "/workspaces",
    response_model=WorkspaceCreated,
    status_code=status.HTTP_201_CREATED,
    summary="Create a workspace",
    tags=WS,
    operation_id="create_workspace",
    openapi_extra=screens("ACC-02", "ACC-05"),
)
async def create_workspace(
    body: WorkspaceCreate,
    idempotency_key: Annotated[str | None, Header(max_length=200)] = None,
    user: SignedInUser = Depends(workspace_creation_limit),
    service: WorkspaceCreationService = Depends(get_workspace_creation_service),
) -> WorkspaceCreated:
    """Screened, provisioned with its country pack and created in the sign-in provider, with you
    as its owner. Requires an `Idempotency-Key`: a retry with the same key and body answers the
    same workspace. Works with or without an active workspace in the session; API keys are
    refused."""
    return await service.create(user, body, idempotency_key)


# Where app/api/v1/router.py includes this module's routers (#799).
ROUTER_ORDER: Final[int] = 1560

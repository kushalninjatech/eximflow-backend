"""Memory: what the AI learned, and people's confirmations (BUILD_PROMPT §11.2). Thin."""

from __future__ import annotations

import uuid
from typing import Annotated, Final

from fastapi import APIRouter, Depends, Query

from app.api.deps import get_memory_service, require
from app.api.screens import screens
from app.core.permissions import Permission
from app.core.purser_constants import MemoryScope, MemoryStatus
from app.schemas.auth import CurrentUser
from app.schemas.memory import MemoryDecision, MemoryPage, MemoryRead
from app.services.memory_service import MemoryService

router = APIRouter(tags=["memory"])

READ = [Depends(require(Permission.MASTER_READ))]
DECIDE = require(Permission.MASTER_WRITE)
Service = Annotated[MemoryService, Depends(get_memory_service)]


@router.get(
    "/parties/{party_id}/memory",
    response_model=list[MemoryRead],
    dependencies=READ,
    openapi_extra=screens("PTY-12"),
)
async def party_memory(party_id: uuid.UUID, service: Service) -> list[MemoryRead]:
    """ "Learned from your history": confirmed facts and those awaiting confirmation."""
    return await service.for_party(party_id)


@router.get("/memory", response_model=MemoryPage, dependencies=READ, openapi_extra=screens("AI-07"))
async def list_memory(
    service: Service,
    status: MemoryStatus | None = None,
    scope: MemoryScope | None = None,
    scope_id: uuid.UUID | None = None,
    needs_review: bool | None = None,
    cursor: str | None = None,
    limit: Annotated[int | None, Query(ge=1, le=200)] = None,
) -> MemoryPage:
    return await service.list(
        status=status,
        scope=scope,
        scope_id=scope_id,
        needs_review=needs_review,
        cursor=cursor,
        limit=limit,
    )


@router.get(
    "/memory/{memory_id}",
    response_model=MemoryRead,
    dependencies=READ,
    openapi_extra=screens("AI-07"),
)
async def get_memory(memory_id: uuid.UUID, service: Service) -> MemoryRead:
    return await service.get(memory_id)


@router.post(
    "/memory/{memory_id}/confirm", response_model=MemoryRead, openapi_extra=screens("PTY-12")
)
async def confirm_memory(
    memory_id: uuid.UUID,
    service: Service,
    body: MemoryDecision | None = None,
    actor: CurrentUser = Depends(DECIDE),
) -> MemoryRead:
    return await service.confirm(memory_id, actor, body.note if body else None)


@router.post(
    "/memory/{memory_id}/reject", response_model=MemoryRead, openapi_extra=screens("PTY-12")
)
async def reject_memory(
    memory_id: uuid.UUID,
    service: Service,
    body: MemoryDecision | None = None,
    actor: CurrentUser = Depends(DECIDE),
) -> MemoryRead:
    return await service.reject(memory_id, actor, body.note if body else None)


# Where app/api/v1/router.py includes this module's routers (#799).
ROUTER_ORDER: Final[int] = 650

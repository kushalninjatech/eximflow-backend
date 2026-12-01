"""Interactions: log a call, meeting, visit or follow-up on any record (ENQ-05, INB-05)."""

from __future__ import annotations

import uuid
from typing import Annotated

from fastapi import APIRouter, Depends, Query, status

from app.api.deps import get_interaction_service
from app.api.screens import screens
from app.core.subjects import SubjectType
from app.schemas.pagination import Page
from app.schemas.records import InteractionCreate, InteractionRead
from app.services.interaction_service import InteractionService

router = APIRouter(prefix="/interactions", tags=["interactions"])

Service = Annotated[InteractionService, Depends(get_interaction_service)]


@router.post(
    "",
    response_model=InteractionRead,
    status_code=status.HTTP_201_CREATED,
    openapi_extra=screens("ENQ-05", "INB-05"),
)
async def log_interaction(body: InteractionCreate, service: Service) -> InteractionRead:
    return await service.log(body)


@router.get(
    "",
    response_model=Page[InteractionRead],
    summary="Interactions on a record, newest first",
    openapi_extra=screens("ENQ-05", "INB-05"),
)
async def list_interactions(
    subject_type: SubjectType,
    subject_id: uuid.UUID,
    service: Service,
    cursor: str | None = None,
    limit: Annotated[int | None, Query(ge=1, le=200)] = None,
) -> Page[InteractionRead]:
    return await service.list(subject_type, subject_id, cursor=cursor, limit=limit)

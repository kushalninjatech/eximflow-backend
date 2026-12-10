"""Skills: versioned procedures for Purser, activated only after their evals pass. Thin."""

from __future__ import annotations

import uuid
from typing import Annotated, Final

from fastapi import APIRouter, Depends, status

from app.api.deps import get_skill_service, require, require_ai
from app.core.ai_features import AIFeature
from app.core.permissions import Permission
from app.schemas.auth import CurrentUser
from app.schemas.skill import (
    SkillCreate,
    SkillDetail,
    SkillRead,
    SkillVersionCreate,
    SkillVersionRead,
)
from app.services.skill_service import SkillService

router = APIRouter(prefix="/skills", tags=["skills"])

READ = [Depends(require(Permission.TRADE_READ))]
MANAGE = require(Permission.AUTOMATIONS_MANAGE)
Service = Annotated[SkillService, Depends(get_skill_service)]


@router.get("", response_model=list[SkillRead], dependencies=READ)
async def list_skills(service: Service) -> list[SkillRead]:
    return await service.list()


@router.post(
    "",
    response_model=SkillDetail,
    status_code=status.HTTP_201_CREATED,
    dependencies=[Depends(MANAGE)],
)
async def create_skill(body: SkillCreate, service: Service) -> SkillDetail:
    return await service.create(body)


@router.get("/{skill_id}", response_model=SkillDetail, dependencies=READ)
async def get_skill(skill_id: uuid.UUID, service: Service) -> SkillDetail:
    return await service.get(skill_id)


@router.post(
    "/{skill_id}/versions",
    response_model=SkillVersionRead,
    status_code=status.HTTP_201_CREATED,
    dependencies=[Depends(MANAGE)],
)
async def add_version(
    skill_id: uuid.UUID, body: SkillVersionCreate, service: Service
) -> SkillVersionRead:
    return await service.add_version(skill_id, body)


@router.post(
    "/{skill_id}/versions/{version_no}/evaluate",
    response_model=SkillVersionRead,
    # Evaluation asks models (ADR 0062): needs Skills on (ADR 0080).
    dependencies=[Depends(MANAGE), Depends(require_ai(AIFeature.SKILLS))],
)
async def evaluate_version(
    skill_id: uuid.UUID, version_no: int, service: Service
) -> SkillVersionRead:
    return await service.evaluate(skill_id, version_no)


@router.post("/{skill_id}/versions/{version_no}/activate", response_model=SkillDetail)
async def activate_version(
    skill_id: uuid.UUID,
    version_no: int,
    service: Service,
    actor: CurrentUser = Depends(MANAGE),
) -> SkillDetail:
    return await service.activate(skill_id, version_no, actor)


@router.post("/{skill_id}/rollback", response_model=SkillDetail)
async def rollback(
    skill_id: uuid.UUID, service: Service, actor: CurrentUser = Depends(MANAGE)
) -> SkillDetail:
    return await service.rollback(skill_id, actor)


# Where app/api/v1/router.py includes this module's routers (#799).
ROUTER_ORDER: Final[int] = 660

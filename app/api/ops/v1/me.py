"""The signed-in platform operator (#168, ADR 0269)."""

from __future__ import annotations

from fastapi import APIRouter, Depends

from app.api.ops.deps import get_operator, get_platform_ops_service
from app.schemas.platform_ops import Operator, OpsOperatorRead
from app.services.platform_ops_service import PlatformOpsService

router = APIRouter()


@router.get(
    "/me",
    response_model=OpsOperatorRead,
    summary="Get the signed-in platform operator",
)
async def get_ops_me(
    operator: Operator = Depends(get_operator),
    service: PlatformOpsService = Depends(get_platform_ops_service),
) -> OpsOperatorRead:
    """Who you are on the operator console, your operator role and how recent your second
    factor is. EximFlow staff only."""
    return service.me(operator)

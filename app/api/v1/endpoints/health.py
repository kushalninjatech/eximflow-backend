"""Health endpoints — `/healthz`: the process is alive. `/readyz`: every dependency answers."""

from __future__ import annotations

from typing import Final

from fastapi import APIRouter, Depends, Response, status

from app.api.deps import get_health_service
from app.schemas.health import Liveness, Readiness
from app.services.health_service import HealthService

router = APIRouter(tags=["health"])


@router.get("/healthz", response_model=Liveness)
async def healthz() -> Liveness:
    return Liveness(status="ok")


@router.get(
    "/readyz",
    response_model=Readiness,
    responses={503: {"model": Readiness, "description": "A dependency is not ready"}},
)
async def readyz(
    response: Response,
    service: HealthService = Depends(get_health_service),
) -> Readiness:
    readiness = await service.readiness()
    if readiness.status != "ok":
        response.status_code = status.HTTP_503_SERVICE_UNAVAILABLE
    return readiness


# Where app/api/v1/router.py includes this module's routers (#799).
ROUTER_ORDER: Final[int] = 10

"""Routes the Windows Tally bridge calls with its own key (ADR 0115-0116) — thin. No user token
is accepted here, and the bridge key is accepted nowhere else."""

from __future__ import annotations

import uuid
from typing import Annotated, Final

from fastapi import APIRouter, Depends, Query

from app.api.deps import get_tally_bridge_service
from app.api.screens import screens
from app.schemas.tally import (
    BridgeRegister,
    BridgeRegistered,
    JobResult,
    JobResultRead,
    LeaseResponse,
)
from app.services.tally.bridge import TallyBridgeService

router = APIRouter(prefix="/bridge/tally", tags=["tally-bridge"])

TLY = screens("TLY-01")


@router.post("/register", response_model=BridgeRegistered, openapi_extra=TLY)
async def register_tally_bridge(
    body: BridgeRegister, service: TallyBridgeService = Depends(get_tally_bridge_service)
) -> BridgeRegistered:
    """The bridge says which machine it runs on, its version and the companies open in Tally."""
    return await service.register(body)


@router.get("/jobs", response_model=LeaseResponse, openapi_extra=TLY)
async def lease_tally_jobs(
    limit: Annotated[int | None, Query(ge=1, le=100)] = None,
    service: TallyBridgeService = Depends(get_tally_bridge_service),
) -> LeaseResponse:
    """Lease the workspace's queued work (ledgers, vouchers, cancellations, name exports). Each
    call hands out work no other bridge holds; leased items return to the queue if their result
    doesn't arrive before `lease_expires_at`."""
    return await service.lease(limit)


@router.post("/jobs/{tally_job_id}/result", response_model=JobResultRead, openapi_extra=TLY)
async def report_tally_job(
    tally_job_id: uuid.UUID,
    body: JobResult,
    service: TallyBridgeService = Depends(get_tally_bridge_service),
) -> JobResultRead:
    """Per-item outcomes. Posting the same result again answers the same; a different result
    for a job already reported is a 409."""
    return await service.report(tally_job_id, body)


# Where app/api/v1/router.py includes this module's routers (#799).
ROUTER_ORDER: Final[int] = 580

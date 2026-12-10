"""Platform insights for operators (#708, ADR 0703): daily snapshots per workspace (activity,
adoption funnel, feature and AI usage, credits, internal cost). Aggregates only, never customer
content. Any operator role reads; refreshing is a write (`operator`, the router's default)."""

from __future__ import annotations

import uuid
from datetime import date

from fastapi import APIRouter, Depends, Query, status

from app.api.deps import get_queue, get_session_factory
from app.api.ops.deps import get_operator
from app.clients.queue.base import TaskQueue
from app.db.session import SessionMaker
from app.schemas.ops_insights import (
    AlertKey,
    OpsInsightsDetail,
    OpsInsightsList,
    OpsInsightsRefreshed,
    SortKey,
    SortOrder,
)
from app.schemas.platform_ops import Operator
from app.services.ops_insights_service import AlertThresholds, OpsInsightsService

router = APIRouter(prefix="/insights")


def get_ops_insights_service(
    sessions: SessionMaker = Depends(get_session_factory),
) -> OpsInsightsService:
    return OpsInsightsService(sessions)


def alert_thresholds(
    inactive_days: int = Query(
        7, ge=1, le=90, description="Days without activity for inactive_7d."
    ),
    stalled_days: int = Query(7, ge=1, le=90, description="Workspace age for stalled_onboarding."),
    stalled_min_steps: int = Query(
        3, ge=2, le=6, description="Funnel steps (created counts) below which onboarding stalls."
    ),
) -> AlertThresholds:
    return AlertThresholds(inactive_days, stalled_days, stalled_min_steps)


@router.get(
    "/workspaces",
    response_model=OpsInsightsList,
    summary="List insights per workspace",
)
async def list_insights(
    range_from: date | None = Query(
        None, alias="from", description="First UTC day (default: 29 days before `to`)."
    ),
    range_to: date | None = Query(None, alias="to", description="Last UTC day (default: today)."),
    sort: SortKey = Query("last_active"),
    order: SortOrder = Query("desc"),
    alert: AlertKey | None = Query(None, description="Only workspaces with this alert."),
    limit: int = Query(200, ge=1, le=500),
    thresholds: AlertThresholds = Depends(alert_thresholds),
    service: OpsInsightsService = Depends(get_ops_insights_service),
) -> OpsInsightsList:
    """Activity, adoption funnel, AI usage, credits and internal cost of every workspace over a
    date range (at most 366 days), from the nightly snapshots, with alerts and totals (sign-ups by
    ISO week). Counts and amounts only, never customer content. EximFlow staff only."""
    return await service.list(
        start=range_from,
        end=range_to,
        sort=sort,
        order=order,
        alert=alert,
        limit=limit,
        thresholds=thresholds,
    )


@router.get(
    "/workspaces/{workspace_id}",
    response_model=OpsInsightsDetail,
    summary="Get one workspace's insights",
)
async def get_insights(
    workspace_id: uuid.UUID,
    range_from: date | None = Query(None, alias="from"),
    range_to: date | None = Query(None, alias="to"),
    thresholds: AlertThresholds = Depends(alert_thresholds),
    service: OpsInsightsService = Depends(get_ops_insights_service),
) -> OpsInsightsDetail:
    """One workspace: its adoption funnel (6 steps), one point per day in the range (days without
    a snapshot are zeros) and AI meters month to date. 404 `workspace_not_found` for an unknown,
    deleted or platform workspace. EximFlow staff only."""
    return await service.detail(workspace_id, start=range_from, end=range_to, thresholds=thresholds)


@router.post(
    "/refresh",
    response_model=OpsInsightsRefreshed,
    status_code=status.HTTP_202_ACCEPTED,
    summary="Recompute today's insights",
)
async def refresh_insights(
    operator: Operator = Depends(get_operator),
    queue: TaskQueue = Depends(get_queue),
    service: OpsInsightsService = Depends(get_ops_insights_service),
) -> OpsInsightsRefreshed:
    """Queue today's snapshot for every active workspace (answers with how many). Operators only;
    reviewers read."""
    return OpsInsightsRefreshed(enqueued=await service.refresh(queue, operator))

"""The accuracy dashboard (screen AI-12; ADR 0210 §6, ADR 0212): how each AI job did in shadow
mode against what people did by hand. Reads history only, so it works with AI off. Thin."""

from __future__ import annotations

import uuid
from datetime import date
from typing import Annotated, Final

from fastapi import APIRouter, Depends, Path, Query

from app.api.deps import get_accuracy_review_service, get_accuracy_service, require, require_any
from app.api.screens import screens
from app.core.permissions import Permission
from app.core.shadow import ShadowJob
from app.schemas.shadow import (
    AccuracyRead,
    SampleReviewCreate,
    SampleVerdictFilter,
    ShadowSamplePage,
    ShadowSampleRead,
)
from app.services.shadow.accuracy import AccuracyService

router = APIRouter(prefix="/ai/accuracy", tags=["ai accuracy"])

Service = Annotated[AccuracyService, Depends(get_accuracy_service)]
ReviewService = Annotated[AccuracyService, Depends(get_accuracy_review_service)]
DateFrom = Annotated[
    date | None, Query(alias="from", description="First day (UTC, by the AI run's date).")
]
DateTo = Annotated[date | None, Query(alias="to", description="Last day, inclusive (UTC).")]


@router.get(
    "",
    response_model=AccuracyRead,
    dependencies=[Depends(require(Permission.TENANT_READ))],
    openapi_extra=screens("AI-12"),
)
async def get_accuracy(
    service: Service,
    date_from: DateFrom = None,
    date_to: DateTo = None,
    job: ShadowJob | None = None,
    confidence: Annotated[float, Query(ge=0.8, le=0.99)] = 0.95,
) -> AccuracyRead:
    """Per AI job over a period (default the last 30 days): runs, comparisons by verdict, the
    match rate (and field accuracy for Document reading) with n and a Wilson interval, critical
    errors, runs still waiting for a person, and the job's mode now. Counts only."""
    return await service.overview(
        date_from=date_from, date_to=date_to, job=job, confidence=confidence
    )


@router.get(
    "/{job}/samples",
    response_model=ShadowSamplePage,
    dependencies=[Depends(require(Permission.AUTOMATIONS_MANAGE))],
    openapi_extra=screens("AI-12"),
)
async def list_accuracy_samples(
    service: Service,
    job: Annotated[ShadowJob, Path(description="The AI job.")],
    verdict: SampleVerdictFilter | None = None,
    critical: bool = False,
    action_type: Annotated[str | None, Query(max_length=40)] = None,
    date_from: DateFrom = None,
    date_to: DateTo = None,
    reviewed: Annotated[
        bool | None, Query(description="Only samples a reviewer has noted (true) or not (false).")
    ] = None,
    cursor: str | None = None,
    limit: Annotated[int | None, Query(ge=1, le=200)] = None,
) -> ShadowSamplePage:
    """What the AI would have done, newest first, and (once compared) what the person did.
    Owners and admins (it shows record values); bank details are always masked."""
    return await service.samples(
        job,
        verdict=verdict,
        critical_only=critical,
        action_type=action_type,
        date_from=date_from,
        date_to=date_to,
        reviewed=reviewed,
        cursor=cursor,
        limit=limit,
    )


@router.post(
    "/samples/{sample_id}/review",
    response_model=ShadowSampleRead,
    operation_id="review_accuracy_sample",
    dependencies=[Depends(require_any(Permission.SETTINGS_MANAGE, Permission.APPROVALS_DECIDE))],
    openapi_extra=screens("AI-12"),
)
async def review_accuracy_sample(
    service: ReviewService,
    sample_id: Annotated[uuid.UUID, Path(description="The sample (shadow run) id.")],
    body: SampleReviewCreate,
) -> ShadowSampleRead:
    """Note why a compared sample came out as it did ("the person was right, the draft was
    outdated"). The verdict and the accuracy numbers don't change. Reviewing again replaces the
    note; the audit log keeps the earlier ones."""
    return await service.review(sample_id, body.note)


# Where app/api/v1/router.py includes this module's routers (#799).
ROUTER_ORDER: Final[int] = 500

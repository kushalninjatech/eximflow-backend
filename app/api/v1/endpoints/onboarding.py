"""Onboarding progress (ONB-01..07, ADR 0119 §2): computed from the workspace's records."""

from __future__ import annotations

from typing import Final

from fastapi import APIRouter, Depends

from app.api.deps import get_getting_started_service, require
from app.api.screens import screens
from app.core.permissions import Permission
from app.core.setup_constants import OnboardingStep
from app.schemas.onboarding import OnboardingRead
from app.services.onboarding_service import GettingStartedService

router = APIRouter(prefix="/onboarding", tags=["onboarding"])

STEP_SCREENS = ("ONB-01", "ONB-02", "ONB-03", "ONB-04", "ONB-05", "ONB-06")


@router.get(
    "",
    response_model=OnboardingRead,
    dependencies=[Depends(require(Permission.TENANT_READ))],
    openapi_extra=screens(*STEP_SCREENS, "ONB-07"),
    summary="Get onboarding progress",
)
async def get_onboarding(
    service: GettingStartedService = Depends(get_getting_started_service),
) -> OnboardingRead:
    """Every step with its state: `done` once its data exists (wherever it was entered),
    `skipped`, or `pending`; `next_step` is where the wizard resumes."""
    return await service.get()


@router.post(
    "/steps/{step}/complete",
    response_model=OnboardingRead,
    dependencies=[Depends(require(Permission.SETTINGS_MANAGE))],
    openapi_extra=screens(*STEP_SCREENS),
    summary="Complete an onboarding step",
)
async def complete_onboarding_step(
    step: OnboardingStep, service: GettingStartedService = Depends(get_getting_started_service)
) -> OnboardingRead:
    """Record that the step is finished (owners and admins). 409 `onboarding_step_incomplete`
    with `missing` while its data doesn't exist yet."""
    return await service.complete(step)


@router.post(
    "/steps/{step}/skip",
    response_model=OnboardingRead,
    dependencies=[Depends(require(Permission.SETTINGS_MANAGE))],
    openapi_extra=screens(*STEP_SCREENS),
    summary="Skip an onboarding step",
)
async def skip_onboarding_step(
    step: OnboardingStep, service: GettingStartedService = Depends(get_getting_started_service)
) -> OnboardingRead:
    """Skip an optional step (owners and admins); the company step can't be skipped (409
    `onboarding_step_required`). Adding the step's data later still marks it done."""
    return await service.skip(step)


# --- #37 getting started


@router.post(
    "/checklist/dismiss",
    response_model=OnboardingRead,
    operation_id="dismiss_getting_started",
    dependencies=[Depends(require(Permission.TENANT_READ))],
    openapi_extra=screens("ONB-08"),
    summary="Dismiss the getting-started checklist",
)
async def dismiss_getting_started(
    service: GettingStartedService = Depends(get_getting_started_service),
) -> OnboardingRead:
    """Hide the checklist for the signed-in person only (repeating it changes nothing)."""
    return await service.dismiss()


@router.post(
    "/checklist/restore",
    response_model=OnboardingRead,
    operation_id="restore_getting_started",
    dependencies=[Depends(require(Permission.TENANT_READ))],
    openapi_extra=screens("ONB-08"),
    summary="Restore the getting-started checklist",
)
async def restore_getting_started(
    service: GettingStartedService = Depends(get_getting_started_service),
) -> OnboardingRead:
    """Show the checklist again for the signed-in person."""
    return await service.restore()


# Where app/api/v1/router.py includes this module's routers (#799).
ROUTER_ORDER: Final[int] = 90

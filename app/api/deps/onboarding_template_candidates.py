"""#692 onboarding template candidates

Moved from `app/api/deps.py` by #799; unchanged."""

from __future__ import annotations

from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps.base import DB
from app.repositories.onboarding_import import OnboardingRepositories
from app.services.onboarding.templates import TemplateCandidateService


def get_template_candidate_service(db: AsyncSession = DB) -> TemplateCandidateService:
    """Template candidates of an onboarding import (IMX-05): read-only, rules over stored rows."""
    return TemplateCandidateService(OnboardingRepositories.on(db))

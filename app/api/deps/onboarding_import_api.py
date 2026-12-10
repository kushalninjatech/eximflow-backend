"""#682 onboarding import API

Moved from `app/api/deps.py` by #799; unchanged."""

from __future__ import annotations

from fastapi import Depends
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps.base import (
    DB,
    get_ai_feature_service,
    get_object_storage,
    get_queue,
    get_tenant_context,
    get_upload_scanner,
)
from app.clients.queue.base import TaskQueue
from app.clients.scanning.base import VirusScanner
from app.clients.storage.base import ObjectStorage
from app.core.config import get_settings
from app.core.tenancy import TenantContext
from app.repositories.identity import TenantRepository
from app.repositories.onboarding_import import OnboardingRepositories
from app.services.ai_feature_service import AIFeatureService
from app.services.onboarding_import_service import (
    OnboardingImportService,
    OnboardingLimits,
)


def get_onboarding_import_service(
    db: AsyncSession = DB,
    ctx: TenantContext = Depends(get_tenant_context),
    storage: ObjectStorage = Depends(get_object_storage),
    scanner: VirusScanner = Depends(get_upload_scanner),
    queue: TaskQueue = Depends(get_queue),
    features: AIFeatureService = Depends(get_ai_feature_service),
) -> OnboardingImportService:
    """Onboarding import batches (IMX-05): files are scanned, stored and queued for reading."""
    settings = get_settings()
    return OnboardingImportService(
        ctx,
        OnboardingRepositories.on(db),
        TenantRepository(db),
        storage,
        scanner,
        queue,
        features,
        OnboardingLimits(
            document_max_bytes=settings.document_max_bytes,
            import_max_bytes=settings.import_max_bytes,
            max_files_per_batch=settings.onboarding_max_files_per_batch,
            max_files_per_request=settings.onboarding_max_files_per_request,
            batch_budget_usd=settings.onboarding_batch_budget_usd,
        ),
    )

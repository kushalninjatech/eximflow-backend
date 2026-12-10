"""#23 autonomy gates (ADR 0213)

Moved from `app/api/deps.py` by #799; unchanged."""

from __future__ import annotations

from fastapi import Depends
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps.base import DB, get_tenant_context
from app.core.tenancy import TenantContext
from app.repositories.approval import ApprovalRepositories
from app.services.automation_readiness_service import (
    AutomationReadinessService,
)


def get_automation_readiness_service(
    db: AsyncSession = DB, ctx: TenantContext = Depends(get_tenant_context)
) -> AutomationReadinessService:
    """Readiness of each automation's actions to run on their own (ADR 0210 §5.4). Reads only."""
    return AutomationReadinessService(ctx, ApprovalRepositories.on(db))

"""#281 report schedule runs (RPT-15, ADR 0393 "Runs"): the runner "Send now" uses."""

from __future__ import annotations

from fastapi import Depends
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps.base import DB, get_object_storage, get_pdf, get_tenant_context
from app.clients.storage.base import ObjectStorage
from app.core.config import get_settings
from app.core.tenancy import TenantContext
from app.repositories.unit_of_work import UnitOfWork
from app.services.export_service import export_settings
from app.services.report_schedule_runner import ReportScheduleRunner


def get_report_schedule_runner(
    db: AsyncSession = DB,
    ctx: TenantContext = Depends(get_tenant_context),
    storage: ObjectStorage = Depends(get_object_storage),
) -> ReportScheduleRunner:
    """Runs a schedule in the request's transaction (the person's context); the PDF renderer is
    made only for a PDF schedule."""
    return ReportScheduleRunner(
        ctx, UnitOfWork(db), storage, get_pdf, export_settings(get_settings())
    )
